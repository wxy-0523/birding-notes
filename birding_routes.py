"""按用户要求查询高德路线，仅返回网页展示所需的内容。"""

import re
from urllib.parse import urlencode

import httpx


AMAP_API = "https://restapi.amap.com/v5"
AMAP_URI = "https://uri.amap.com"
MODE_NAMES = {"transit": "公交／地铁", "walking": "步行", "driving": "驾车", "bicycling": "骑行"}
URI_MODES = {"transit": "bus", "walking": "walk", "driving": "car", "bicycling": "ride"}
ROUTE_REQUEST = re.compile(
    r"(?:怎么|怎样|如何)(?:才能|可以|能)?(?:去|前往|到(?:达)?|走|过去|坐车|乘车)"
    r"|(?:怎么|怎样|如何)(?:坐|乘|换乘)(?:公交|地铁|车)|(?:怎么|怎样|如何)(?:从.{1,35}(?:去|到)|.{0,12}过去)"
    r"|导航|路线|线路规划|交通方式|交通攻略|交通指引|出行方式|乘车方案|怎么换乘|在哪换乘"
    r"|坐(?:哪路|哪趟|几号线|哪条线)|(?:步行|骑车|骑行|开车|驾车)(?:去|到|要多久|多久)"
    r"|从.{1,45}(?:到|去|前往).{1,45}(?:多久|多远)"
)
SKIP_ROUTE = re.compile(r"(?:不用|不要|不必|无需|先别|先不|暂不|取消).{0,10}(?:路线|导航|(?:查|问)?怎么去)")
RETURN_TO_PLANNING = re.compile(r"(?:推荐|找几个|还有哪些).{0,18}(?:观鸟点|点位|公园|湿地|观鸟地点)|天气|观鸟指数|哪些鸟|鸟种")
CHANGE_MODE = re.compile(r"^(?:那|如果|改成|换成|换|我想)?(?:坐|乘坐?)?(?:地铁|公交|步行|骑车|骑行|开车|驾车)(?:呢|吧|可以吗|试试)?[？?。！!]*$")


def wants_route(question, pending=False, previous_navigation=False):
    question = question.strip()
    if SKIP_ROUTE.search(question):
        return False
    transport_question = re.sub(r"(?:观鸟|徒步|游览|园内|园区内)(?:的)?路线", "", question)
    return bool(
        ROUTE_REQUEST.search(transport_question)
        or (previous_navigation and CHANGE_MODE.fullmatch(question))
        or (pending and not RETURN_TO_PLANNING.search(question))
    )


class MapServiceError(Exception):
    pass


def map_data(client, path, **params):
    response = client.get(f"{AMAP_API}/{path}", params=params)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        code = str(data.get("infocode", "")) if isinstance(data, dict) else ""
        if code in {"10001", "10002", "10005", "10007", "10009", "10012"}:
            raise MapServiceError("高德拒绝了访问。请核对侧栏的「Web 服务」Key 和开放平台权限。")
        if code in {"10003", "10004", "10019", "10020", "10021", "10029", "10044"}:
            raise MapServiceError("高德服务暂时达到调用限制，请稍后再试。")
        raise MapServiceError("高德暂时无法完成查询。")
    return data


def place_choices(client, key, name, city):
    data = map_data(client, "place/text", key=key, keywords=name, region=city,
                    city_limit="true", page_size=8)
    places = {}
    for poi in data.get("pois") or []:
        location = poi.get("location")
        if isinstance(location, str) and re.fullmatch(r"-?\d+(?:\.\d{1,6})?,-?\d+(?:\.\d{1,6})?", location):
            places.setdefault(location, {**poi, "location": location})
    candidates = list(places.values())
    exact = [poi for poi in candidates if name == poi["name"]]
    return exact or candidates


def text_field(value):
    return value if isinstance(value, str) else ""


def number_field(value):
    value = str(value)
    return int(value) if value.isascii() and value.isdigit() else None


def transit_steps(transit):
    steps = []
    for segment in transit.get("segments") or []:
        walking = segment.get("walking") or {}
        distance = number_field(walking.get("distance"))
        if distance:
            steps.append(f"步行约 {distance} 米")
        bus = segment.get("bus") or {}
        lines = bus.get("buslines") or []
        if lines:
            line = lines[0]
            start = (line.get("departure_stop") or {}).get("name")
            end = (line.get("arrival_stop") or {}).get("name")
            name = text_field(line.get("name"))
            if name and start and end:
                steps.append(f"从{start}乘坐 {name}，到{end}下车")
        railway = segment.get("railway") or {}
        start = (railway.get("departure_stop") or {}).get("name")
        end = (railway.get("arrival_stop") or {}).get("name")
        if railway.get("name") and start and end:
            steps.append(f"从{start}乘坐 {railway['name']}，到{end}下车")
        taxi = segment.get("taxi") or {}
        if taxi.get("startname") and taxi.get("endname"):
            steps.append(f"从{taxi['startname']}打车到{taxi['endname']}")
    return steps


def query_birding_route(key, origin, destination, origin_city, destination_city, mode):
    origin, destination, origin_city, destination_city = (
        value.strip() for value in (origin, destination, origin_city, destination_city)
    )
    if not all((origin, destination, origin_city, destination_city)):
        return {"status": "clarify", "message": "请补充具体的起点、目的地以及所在城市。"}
    if mode not in MODE_NAMES:
        return {"status": "clarify", "message": "可查公交／地铁、步行、骑行和驾车。请确认出行方式。"}
    result = {
        "status": "unavailable",
        "url": f"{AMAP_URI}/search?" + urlencode({
            "keyword": destination, "city": destination_city, "src": "birding-assistant", "callnative": 1,
        }),
    }
    if not key:
        return {**result, "message": "在侧栏添加高德 Web 服务 Key 后可在这里查看具体路线。也可以先打开高德查看目的地。"}
    try:
        with httpx.Client(timeout=8) as client:
            points = []
            for label, name, city in (("起点", origin, origin_city), ("目的地", destination, destination_city)):
                choices = place_choices(client, key, name, city)
                if len(choices) != 1:
                    options = [
                        " · ".join(filter(None, (text_field(poi.get(field)) for field in ("name", "adname", "address"))))
                        for poi in choices[:3]
                    ]
                    note = f"请确认{label}「{name}」具体指哪里。" if options else f"高德没找到{city}的{label}「{name}」。请试试完整名称或附近地标。"
                    return {"status": "clarify", "message": note, "choices": options}
                points.append(choices[0])
            start, end = points
            src, dst = start["location"], end["location"]
            result.update({
                "origin": start["name"], "destination": end["name"], "mode": MODE_NAMES[mode],
                "url": f"{AMAP_URI}/navigation?" + urlencode({
                    "from": f"{src},{start['name']}", "to": f"{dst},{end['name']}",
                    "mode": URI_MODES[mode], "src": "birding-assistant", "callnative": 1,
                }),
                "has_endpoints": True,
            })
            if src == dst:
                return {**result, "message": "地图上起点和终点是同一处，请核对地名或入口。"}
            path = mode
            params = {"key": key, "origin": src, "destination": dst, "show_fields": "cost"}
            if mode == "transit":
                path = "transit/integrated"
                city1, city2 = (text_field(poi.get("citycode")) for poi in points)
                if not city1 or not city2:
                    return {**result, "message": "高德未返回地点的公交城市代码，请在地图中查询。"}
                params.update(city1=city1, city2=city2)
            data = map_data(client, f"direction/{path}", **params)
    except MapServiceError as error:
        return {**result, "message": str(error)}
    except (httpx.HTTPError, ValueError):
        return {**result, "message": "连接高德失败，请稍后重试或打开地图查看。"}

    route = data.get("route") or {}
    alternatives = route.get("transits" if mode == "transit" else "paths") or []
    for path in alternatives:
        if mode == "transit":
            steps = transit_steps(path)
        else:
            steps = [step["instruction"] for step in path.get("steps") or [] if step.get("instruction")]
        if steps:
            return {
                **result, "status": "ok", "steps": steps,
                "distance": number_field(path.get("distance")),
                "seconds": number_field((path.get("cost") or {}).get("duration") or path.get("duration")),
            }
    return {**result, "message": "高德没有返回这两个地点之间可用的路线详情，可以打开地图换一种出行方式。"}
