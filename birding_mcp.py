"""调用公开 GBIF MCP 服务的只读鸟类观测查询。"""

import json
import re

import httpx


GBIF_MCP_URL = "https://gbif-biodiversity.caseyjhand.com/mcp"
PROTOCOL = "2025-06-18"


def post_message(client, method, params=None, request_id=None):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if request_id is not None:
        message["id"] = request_id

    with client.stream("POST", GBIF_MCP_URL, json=message) as response:
        response.raise_for_status()
        if request_id is None:
            return {}, response.headers
        if "text/event-stream" not in response.headers.get("content-type", ""):
            response.read()
            return response.json(), response.headers

        data = []
        for line in response.iter_lines():
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
            elif not line and data:
                payload = json.loads("\n".join(data))
                if payload.get("id") == request_id:
                    return payload, response.headers
                data.clear()
    raise ValueError("MCP 服务没有返回本次请求的结果。")


def gbif_observations(scientific_name, country, month):
    scientific_name = " ".join(scientific_name.split())
    country = country.strip().upper()
    if not re.fullmatch(r"[A-Z][a-z]{1,39} [a-z][a-z-]{1,39}", scientific_name):
        return {"error": "请使用鸟种的双名学名。"}
    if not re.fullmatch(r"[A-Z]{2}", country) or type(month) is not int or not 1 <= month <= 12:
        return {"error": "请提供两位国家或地区代码和 1 至 12 的月份。"}

    try:
        with httpx.Client(timeout=12, headers={"Accept": "application/json, text/event-stream"}) as client:
            init, headers = post_message(client, "initialize", {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "birding-companion", "version": "1.0"},
            }, 1)
            client.headers["MCP-Protocol-Version"] = init["result"]["protocolVersion"]
            if session := headers.get("Mcp-Session-Id"):
                client.headers["Mcp-Session-Id"] = session
            post_message(client, "notifications/initialized")
            payload, _ = post_message(client, "tools/call", {
                "name": "gbif_search_occurrences",
                "arguments": {
                    "scientificName": scientific_name, "country": country, "month": month,
                    "basisOfRecord": "HUMAN_OBSERVATION", "limit": 3,
                },
            }, 2)
        result = payload["result"]
        if result.get("isError"):
            return {"error": "GBIF MCP 无法完成此查询，请核对鸟名或地区后重试。"}
        records = result["structuredContent"]
        observations = [
            {"date": (observation.get("eventDate") or "")[:10],
             "province": observation.get("stateProvince"),
             "dataset": observation.get("datasetName"),
             "source": f"https://www.gbif.org/occurrence/{observation['key']}"}
            for observation in records["occurrences"][:3]
        ]
        return {"scientific_name": scientific_name, "country": country, "month": month,
                "samples": observations, "total_records": records["totalCount"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"error": "GBIF MCP 暂不可用，可以继续查看本地图鉴或使用网页搜索。"}
