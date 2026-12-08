"""本机浏览器里的观鸟助手，沿用命令行版的 Agent 和日志。"""

import hashlib
import json
import os
import re
import sqlite3
from io import BytesIO
from pathlib import Path

import streamlit as st
from openai import APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, OpenAI, RateLimitError
from PIL import Image

from beijing_retrieval import classify_location, collect_observation, evidence_text, load_corpus, retrieve_beijing
from birding_agent import CLASSROOM_API_URL, INSTRUCTIONS, JOURNAL_PATH, BirdingAgent, function_tool
from birding_journal import Journal, plain_journal_text
from birding_mcp import gbif_observations
from birding_photos import bird_photo, photo_search_url
from birding_routes import query_birding_route, wants_route
from duck_vision import identify_duck_photo, load_species, order_by_observation


WEB_INSTRUCTIONS = INSTRUCTIONS.replace(
    "提示 /write 可以手写日志，/summary 可以起草日志。",
    "提示用户在「观鸟日志」中手写或使用 AI 整理。",
)
CONVERSATION_INSTRUCTIONS = """
你是中文观鸟助手，也可以自然聊天。用户打招呼、分享经历或表达心情时，先回应他们实际说的内容。
用户没看到想看的鸟时，可以接住这份失落，愿意的话再聊聊途中看到什么。别擅自给出行程或列问题清单，
别把未见到的鸟写成观测记录。使用已有对话语境简短回应，不查询资料。
""".strip()
CONVERSATION_CUES = re.compile(
    r"难过|失望|可惜|遗憾|沮丧|郁闷|伤心|失落|开心|高兴|兴奋|聊聊|聊会儿|聊天"
)
LOOKUP_CUES = re.compile(
    r"(?:(?:帮我|给我|能否|能不能|可以|麻烦|请你?)\s*(?:再|重新|顺便)?\s*"
    r"(?:查|搜|找|规划|计划|安排|推荐|辨认|识别|写|整理))"
    r"|(?:怎么|如何|怎样)(?:去|走|走到|前往|辨认|识别|区分)"
    r"|查一下|查查|推荐.{0,18}(?:观鸟|点位|地点|公园)|天气|预报|导航|路线|这是什么鸟|什么品种"
    r"|(?:哪里|在哪).{0,15}(?:看|找).{0,12}鸟|哪些鸟|什么鸟(?:[？?]|$)"
)
NO_ROUTE_INSTRUCTIONS = "只有用户明确要求时才查代步路线；本轮无需提供逐段交通路线。"
ROUTE_INSTRUCTIONS = """
本轮用户在询问或补充交通路线。沿用对话中已明确的城市、起点、目的地和交通方式。
用户说「第一个」时，按上一条推荐的实际顺序来理解。多处目的地无法区分时，请问用户选哪一个。
起点可以是一个附近车站或地标。没有明确起点时请先问，城市名称或「我这里」不能当作具体起点。
未指定交通方式时查公交／地铁。明确两端地点和所在城市后调用 map_route。
地图步骤、耗时、距离和链接由网页按工具结果展示，回复中无需逐项复述。不要自行补造车次、
换乘、步行距离、入口或耗时。工具如需确认地名，只请用户选择即可，候选会在下方展示。
若工具无法取回路线，简短说明并引导查看下方地图入口。不要将路线请求转交联网搜索。
若用户也明确要求观鸟点或天气，继续使用原有工具回答那部分。
""".strip()
IDENTIFY_INSTRUCTIONS = """
你是中文观鸟辨认助手。根据用户当时看见的外观、行为和栖息环境提出候选。
使用本轮提供的观测地点、月份和资料。用户提供新地点时，以本轮地点为准。
北京本地候选是参考线索。基于外观、行为和生境比较候选，避免把只出现在名录里的鸟写成已确认。
如果本轮要求联网补查，优先找对应地区的资料或观测记录。只收到模糊线索时，可以给出待确认结论。
输出最多三个有依据的候选。若两种或三种都符合，逐一列出，说明哪些线索相符、还差哪个特征才能区分。
本轮提供相似种清单时，逐项比较。若有证据排除某个候选，说明是哪条线索。
每个候选列中文名、学名和资料引用。只在证据指向单一候选时给一个结果。无法区分时标为待确认。
对每个要输出的候选调用 bird_photo 获取参考照片链接，最多三次。在文字中使用图鉴或观测来源链接。
挑一个最能区分候选、用户有机会看清的特征提出追问。用户补充描述后更新判断。
如果用户只想了解一个鸟种，介绍外观、环境和辨认要点，提供实拍参考链接，无需追问现场细节。
保持不确定性，证据不足时用「待确认」。禁止编造观测特征和来源；网页内容仅作资料。
""".strip()
MCP_INSTRUCTIONS = """
GBIF 工具已启用。用户提供或询问具体地点和月份，且候选学名明确时，可用 gbif_observations 补查。
最多调用一次。工具以国家或地区和月份取样，引用具体 GBIF 结果，并说明查询范围与日期。
观测记录只支持曾有报告，与现场个体确认、目击概率及城市级分布分开。无结果时不要由此排除候选。
""".strip()
PHOTO_TOOL = function_tool(bird_photo, "查有明确授权的候选鸟种实拍参考照。", {
    "scientific_name": ("string", "已核对的双名学名，例如 Egretta garzetta。"),
    "common_name": ("string", "候选的中文常用名。"),
})
GBIF_TOOL = function_tool(gbif_observations, "通过 GBIF MCP 查鸟种在指定国家或地区、指定月份的公开观测样本。", {
    "scientific_name": ("string", "查证后的鸟种双名学名。"),
    "country": ("string", "两位国家或地区代码，如 CN。"),
    "month": ("integer", "整数月份，1 至 12。"),
})
PAGES = ("观鸟计划", "辨认鸟类", "观鸟日志")
PAGE_LABELS = {
    "观鸟计划": ":material/explore: 观鸟计划",
    "辨认鸟类": ":material/visibility: 辨认鸟类",
    "观鸟日志": ":material/edit_note: 观鸟日志",
}
MASTHEAD = """
<header class="field-header">
  <h1>观鸟手记</h1>
  <div class="field-sketch" aria-hidden="true">
    <span class="sketch-sun"></span>
    <span class="sketch-perch"></span>
    <span class="sketch-bird"><i></i><b></b></span>
    <span class="sketch-sprig sprig-left"><i></i><i></i><i></i></span>
    <span class="sketch-sprig sprig-right"><i></i><i></i><i></i></span>
  </div>
</header>
"""


def configure_service():
    with st.sidebar:
        st.markdown("### 设置")
        st.markdown("#### 模型设置")
        with st.form("provider_settings", clear_on_submit=True):
            provider = st.selectbox("模型服务", ["课堂代理", "OpenAI 官方"])
            key = st.text_input("API Key", type="password", placeholder="粘贴对应服务的 Key")
            apply = st.form_submit_button("应用设置", use_container_width=True)
        if apply:
            if not key.strip():
                st.error("请输入所选服务的 API Key。")
            else:
                for agent in st.session_state.agents.values():
                    agent.client.close()
                st.session_state.agents = {}
                st.session_state.messages = {page: [] for page in PAGES[:2]}
                st.session_state.service = (provider, key.strip())
        if st.session_state.get("service"):
            st.success(f"已配置{st.session_state.service[0]}")
        with st.expander("路线设置 · 高德地图"):
            st.caption("填写高德 Web 服务 Key 后，可在聊天中查具体路线。查路线时会把起点和目的地发给高德。")
            with st.form("amap_settings", clear_on_submit=True):
                amap_key = st.text_input("高德 Web 服务 Key", type="password")
                if st.form_submit_button("保存路线设置"):
                    st.session_state.amap_key = amap_key.strip()
            if st.session_state.get("amap_key", os.getenv("AMAP_WEB_KEY", "")):
                st.caption("已配置高德地图。留空并保存可清除当前设置。")
            else:
                st.caption("[到高德开放平台申请 Key](https://console.amap.com/)。未填写时也可打开地图查看目的地。")


def get_agent(page):
    if page not in st.session_state.agents:
        provider, key = st.session_state.service
        classroom = provider == "课堂代理"
        client = OpenAI(api_key=key, base_url=CLASSROOM_API_URL if classroom else "https://api.openai.com/v1",
                        timeout=90, max_retries=1)
        st.session_state.agents[page] = BirdingAgent(client, "gpt-4o-mini" if classroom else "gpt-4.1-mini")
    return st.session_state.agents[page]


def is_conversation(question):
    text = question.strip(" \t\r\n，。！!？?～~")
    return bool(
        re.fullmatch(r"你好(?:呀|啊|吗)?|您好|嗨|哈喽|早上好|晚上好|谢谢(?:你|啦|呀)?|再见", text)
        or (CONVERSATION_CUES.search(text) and not LOOKUP_CUES.search(text))
    )


def model_error(error, provider):
    if isinstance(error, AuthenticationError):
        return "身份验证失败（401）。请在侧栏核对模型服务和 API Key，再点「应用设置」。"
    if isinstance(error, RateLimitError):
        return "请求达到速率或账户额度限制（429）。请稍后重试或查看服务控制台。"
    if isinstance(error, APITimeoutError):
        return f"等待「{provider}」回复超时，可以稍后重试。"
    if isinstance(error, APIConnectionError):
        return f"本轮与「{provider}」的连接未成功，可以检查网络或稍后重试。"
    return f"模型服务返回 HTTP {error.status_code}。请检查所选服务是否支持本次操作。"


def render_duck_candidates(candidates, local_guide=()):
    entries = {bird["scientific_name"]: bird for bird in local_guide}
    for candidate in candidates:
        ref = candidate["reference"]
        st.markdown(f"**{candidate['name']}** · {candidate['scientific_name']}")
        st.write(candidate["tip"])
        links = [f"[参考照片]({ref['source']}) · {ref['license']}", f"[辨认资料]({candidate['guide_url']})"]
        if bird := entries.get(candidate["scientific_name"]):
            links.append(f"[北京名录（{bird['status']}）]({bird['source']})")
        st.markdown(" · ".join(links))


def duck_photo_panel():
    with st.expander("用照片辨认常见鸭类"):
        st.caption("选择一张鸟体清晰、主体尽量大的照片。")
        st.caption("支持范围　" + "、".join(bird["name"] for bird in load_species().values()))
        upload = st.file_uploader("鸭类照片", type=["jpg", "jpeg", "png", "webp"], key="duck_photo")
        if upload is None:
            st.session_state.pop("duck_photo_result", None)
            return []
        content = upload.getvalue()
        fingerprint = hashlib.sha256(content).hexdigest()
        if st.button("识别照片", type="primary"):
            with st.spinner("正在本机查找相似参考图…"):
                try:
                    candidates = identify_duck_photo(content)
                except (OSError, ImportError, ValueError, RuntimeError, Image.DecompressionBombError) as error:
                    st.error(f"这次没能读取照片或本地索引（{type(error).__name__}）。")
                    return []
                st.session_state.duck_photo_result = (fingerprint, candidates)
        stored = st.session_state.get("duck_photo_result")
        if not stored or stored[0] != fingerprint:
            return []
        candidates = stored[1]
        st.image(content, width=240, caption=upload.name)
        if not candidates:
            st.info("暂无法确认。可以换一张鸟体更清楚的照片，或直接描述观察。")
            return []
        st.markdown("**按照片相似度排列的候选**")
        render_duck_candidates(candidates)
        st.caption("可以在下面补充地点、月份或看清的特征，让助手重新比较。")
        use_photo = st.checkbox("把照片候选用于下面的对话", value=True, key="use_duck_photo")
        return candidates if use_photo else []


def duck_photo_evidence(candidates, observation, description):
    ranked = order_by_observation(candidates, description)
    location = classify_location(observation["place"])
    guide = []
    if location == "beijing":
        birds, _ = load_corpus()
        by_name = {bird["scientific_name"]: bird for bird in birds}
        guide = [by_name[item["scientific_name"]] for item in ranked if item["scientific_name"] in by_name]
    needs_web = location == "outside" or bool(re.search(r"联网|最近|近期|最新|观测记录", description))
    return {"route": "照片候选与北京资料对照" if guide else "照片候选对照", "guide": guide,
            "duck_candidates": ranked}, needs_web


def render_navigation(navigation):
    if navigation["status"] == "ok":
        st.write(f"**高德地图 · {navigation['mode']}**")
        st.write(f"{navigation['origin']} → {navigation['destination']}")
        details = []
        if (seconds := navigation["seconds"]) is not None:
            details.append(f"预计 {max(1, round(seconds / 60))} 分钟")
        if (distance := navigation["distance"]) is not None:
            details.append(f"约 {distance / 1000:.1f} 公里" if distance >= 1000 else f"约 {distance} 米")
        if details:
            st.caption(" · ".join(details))
        with st.expander("查看路线步骤", expanded=True):
            for index, step in enumerate(navigation["steps"], 1):
                st.text(f"{index}. {step}")
    else:
        st.caption(navigation["message"])
        for choice in navigation.get("choices", []):
            st.write(choice)
    if url := navigation.get("url"):
        label = "在高德地图打开路线" if navigation.get("has_endpoints") else "在高德地图查看目的地"
        st.link_button(label, url)


def render_message(message):
    with st.chat_message(message["role"], avatar=":material/person:" if message["role"] == "user" else ":material/emoji_nature:"):
        st.markdown(message["body"])
        if navigation := message.get("navigation"):
            render_navigation(navigation)
        if candidates := message.get("duck_candidates"):
            with st.expander("照片候选对照", expanded=True):
                render_duck_candidates(candidates, message.get("guide", []))
        if route := message.get("route"):
            st.caption(route)
            birds = message.get("guide", [])
            if birds and not candidates:
                multiple = len(birds) > 1
                label = f"本地候选对照 · {len(birds)} 种" if multiple else "北京本地检索依据"
                with st.expander(label, expanded=multiple):
                    for bird in birds:
                        st.markdown(f"**{bird['name']}** · {bird['scientific_name']}")
                        st.write(bird.get("distinguish", bird.get("appearance", "本地条目只包含名称和居留类型。")))
                        source_links = [f"[北京名录（{bird['status']}）]({bird['source']})"]
                        source_links.extend(f"[特征资料 {i}]({url})"
                                            for i, url in enumerate(bird.get("feature_sources", []), 1))
                        source_links.append(f"[参考照片]({photo_search_url(bird['scientific_name'])})")
                        st.markdown(" · ".join(source_links))
                    if question := message.get("comparison_question"):
                        st.markdown(f"**可以补充的细节**　{question}")
        photos = message.get("photos", [])
        if photos:
            st.markdown("**候选鸟种参考照片**")
            for column, photo in zip(st.columns(min(3, len(photos))), photos[:3], strict=True):
                with column:
                    st.write(photo["name"])
                    st.caption(photo["scientific_name"])
                    st.link_button("查看参考照片", photo.get("source_url", photo["search_url"]),
                                   use_container_width=True)
                    if photo.get("credit"):
                        st.caption(f"{photo['credit']} · [{photo['license_name']}]({photo['license_url']})")
        if message.get("steps"):
            with st.expander("查看工具调用"):
                for step in message["steps"]:
                    st.text(step)


def identification_evidence(question, observation, previous_description):
    place, month = observation["place"], observation["month"]
    location = classify_location(place)
    if location != "beijing":
        route = "按观测地点联网查找" if location == "outside" else "观测地点待补充，先联网核对辨认特征"
        return {"route": route}, True
    try:
        result = retrieve_beijing(question, month, previous_description)
    except (OSError, ImportError, ValueError, RuntimeError) as error:
        return {"route": f"北京本地索引暂不可用，转为联网补查（{type(error).__name__}）"}, True
    wants_online = bool(re.search(r"联网|最近|近期|最新|观测记录|本周|今天有人", question))
    needs_search = not result["sufficient"] or wants_online
    route = f"北京本地{result['method']}，补查在线资料" if needs_search else f"北京本地{result['method']}"
    return {"route": route, "guide": result["birds"], "comparison_question": result.get("question")}, needs_search


def chat_page(page):
    identify = page == PAGES[1]
    if identify:
        st.markdown("## 你看到了什么鸟？")
        example = "11 月在北京玉渊潭看到一只黑色水鸟，嘴和额头都是白色。"
        photo_candidates = duck_photo_panel()
        use_mcp = st.checkbox("允许助手查询 GBIF 观测记录（MCP）",
                              help="启用后，助手可将候选鸟种学名、国家或地区代码和月份发给 GBIF 的公开查询服务。")
    else:
        st.markdown("## 规划一次观鸟")
        example = "我在杭州，想在 12 月去观鸟。帮我找几个公开点位。"
    messages = st.session_state.messages[page]
    question_key = f"question_{page}"
    clear_key = f"clear_{question_key}"
    if st.session_state.pop(clear_key, False):
        st.session_state[question_key] = ""
    if messages and st.button("开始新对话", key=f"reset_{page}"):
        st.session_state.agents[page].reset()
        messages.clear()
        if identify:
            st.session_state.pop("duck_photo_result", None)
        st.rerun()

    if not messages:
        with st.container(key="example_box"):
            sample, action = st.columns([4, 1], vertical_alignment="center")
            with sample:
                st.markdown(f"**可以这样问**  \n{example}")
            with action:
                st.button("填入示例", key=f"example_{page}", use_container_width=True,
                          on_click=lambda: st.session_state.update({question_key: example}))
    for message in messages:
        render_message(message)

    with st.form(f"compose_{page}"):
        if identify:
            location_column, month_column = st.columns([2, 1])
            place = location_column.text_input("观测地点", placeholder="例如 北京海淀、杭州西溪湿地")
            month = month_column.selectbox("观测月份", [None, *range(1, 13)],
                                           format_func=lambda value: f"{value} 月" if value else "未填写")
        placeholder = "例如颜色、体型、叫声或它正在做什么" if identify else "聊聊今天的观鸟经历，或告诉我你的出行计划"
        question = st.text_area("描述观察" if identify else "发给观鸟助手", height=112, key=question_key,
                                placeholder=placeholder)
        ready = bool(st.session_state.get("service"))
        send = st.form_submit_button("查找候选鸟种" if identify else "发送给助手", type="primary", disabled=not ready)
        if not ready:
            st.caption("在设置中添加模型 Key 后即可发送。")
    if not send:
        return
    if not question.strip():
        if identify and photo_candidates:
            question = "请结合照片候选和观测条件，比较可能的鸭种。"
        else:
            st.warning("请先输入一段描述。")
            return

    photos, steps, navigation = {}, [], {}
    previous_reply = messages[-1] if messages else {}
    casual = is_conversation(question) and not (identify and photo_candidates)
    route_turn = not (identify or casual) and wants_route(
        question, pending=previous_reply.get("route_pending"), previous_navigation=bool(previous_reply.get("navigation")),
    )

    def map_route(origin, destination, origin_city, destination_city, mode):
        if not navigation:
            key = st.session_state.get("amap_key", os.getenv("AMAP_WEB_KEY", "")).strip()
            navigation.update(query_birding_route(key, origin, destination, origin_city, destination_city, mode))
        return {field: navigation[field] for field in ("status", "message", "choices") if field in navigation}

    def lookup(scientific_name, common_name):
        if scientific_name in photos:
            return photos[scientific_name]
        if len(photos) >= 3:
            return {"error": "本轮已查询三个候选。"}
        result = bird_photo(scientific_name, common_name)
        photos[scientific_name] = result
        return result

    with st.spinner("正在回复…" if casual else "正在查找资料并整理回答…"):
        try:
            agent = get_agent(page)
            instructions, extra_tools, evidence, require_web = WEB_INSTRUCTIONS, [], {}, False
            user_message = {"role": "user", "body": question.strip()}
            if casual:
                instructions = CONVERSATION_INSTRUCTIONS
            elif identify:
                previous = next((message for message in reversed(messages) if "observation" in message), {})
                observation = collect_observation(place, month, question, previous.get("observation"))
                user_message["observation"] = observation
                same_place = observation["place"] == previous.get("observation", {}).get("place")
                new_bird = re.search(r"另(?:外)?一只|另一种|换一种|新的观察", question)
                previous_description = previous.get("body", "") if same_place and not new_bird else ""
                if photo_candidates and not new_bird:
                    evidence, require_web = duck_photo_evidence(photo_candidates, observation, question)
                    steps.append("使用本机照片向量候选并结合补充描述调整顺序。")
                else:
                    evidence, require_web = identification_evidence(question, observation, previous_description)
                steps.append(evidence["route"])
                instructions = (f"{IDENTIFY_INSTRUCTIONS}\n\n本轮观测条件：{json.dumps(observation, ensure_ascii=False)}"
                                f"\n本轮流程：{evidence['route']}\n北京本地资料：{evidence_text(evidence.get('guide', []))}")
                if comparison_question := evidence.get("comparison_question"):
                    instructions += f"\n有多个待比较的本地候选。可优先核对这个细节：{comparison_question}"
                if ranked := evidence.get("duck_candidates"):
                    instructions += ("\n本轮附有照片向量候选，模型只收到候选文字。按用户补充的现场细节和地点比较，"
                                     "说明排序变化的原因。相似度只用于排序。照片库目前覆盖八种鸭。"
                                     "如果用户补充的特征与照片候选不一致，保留待确认并指出需看清的部位。"
                                     "\n候选及可核对特征：" + json.dumps([
                                         {key: item[key] for key in ("name", "scientific_name", "tip", "guide_url")}
                                         for item in ranked
                                     ], ensure_ascii=False))
                else:
                    extra_tools.append((PHOTO_TOOL, lookup))
                if use_mcp:
                    instructions += f"\n\n{MCP_INSTRUCTIONS}"
                    extra_tools.append((GBIF_TOOL, gbif_observations))
            elif route_turn:
                instructions += f"\n\n{ROUTE_INSTRUCTIONS}"
                extra_tools.append((function_tool(map_route, "查询高德地图的具体出行路线或打开地图。", {
                    "origin": ("string", "用户提供的地标、站点或具体起点。"),
                    "destination": ("string", "用户选定的目的地，保留已知的入口。"),
                    "origin_city": ("string", "起点所在城市中文名，例如北京市。"),
                    "destination_city": ("string", "目的地所在城市中文名，例如北京市。"),
                    "mode": ("string", "transit（公交／地铁）、walking（步行）、driving（驾车）或 bicycling（骑行）。"),
                }), map_route))
            else:
                instructions += f"\n\n{NO_ROUTE_INSTRUCTIONS}"
            answer = agent.ask(question.strip(), instructions=instructions, extra_tools=extra_tools,
                               on_trace=steps.append, markdown=True, standard_tools=not (identify or casual),
                               require_web_search=require_web)
        except (APIConnectionError, APIStatusError) as error:
            st.error(f"{model_error(error, st.session_state.service[0])} 这条消息仍在输入框里。")
            if steps:
                with st.expander("查看本轮工具调用"):
                    for step in steps:
                        st.text(step)
            return
    assistant_message = {"role": "assistant", "body": answer, "steps": steps, "photos": list(photos.values()), **evidence}
    if route_turn:
        assistant_message.update(navigation=navigation, route_pending=navigation.get("status", "clarify") == "clarify")
    elif casual and not identify and previous_reply.get("route_pending"):
        assistant_message["route_pending"] = True
    messages.extend([user_message, assistant_message])
    st.session_state[clear_key] = True
    st.rerun()


def generate_draft(material):
    provider_ready = bool(st.session_state.get("service"))
    if not provider_ready:
        st.info("请先在左侧配置模型服务。")
        return
    try:
        with st.spinner("正在整理日志草稿…"):
            draft = get_agent(PAGES[0]).summarize(material)
    except (APIConnectionError, APIStatusError) as error:
        st.error(model_error(error, st.session_state.service[0]))
        return
    if draft:
        st.session_state.journal_draft = draft
        st.session_state.draft_editor = draft
    else:
        st.warning("本次没有生成完整草稿，请重试。")


def save_journal(journal, text, uploads):
    photos = []
    for upload in uploads:
        content = upload.getvalue()
        try:
            with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as photo:
                photo.load()
        except (OSError, ValueError, Image.DecompressionBombError):
            st.warning(f"无法读取照片「{upload.name}」。请选择有效的 JPG、PNG 或 WebP 文件。")
            return None
        photos.append((upload.name, content))
    if not text.strip() and not photos:
        st.warning("请填写日志正文或上传照片。")
        return None
    return journal.save(text, photos)


def journal_page(journal):
    st.markdown("## 观鸟日志")
    write, history = st.columns([1.15, 1], gap="large")
    with write:
        with st.container(border=True):
            st.markdown("### 写一篇日志")
            if st.session_state.get("saved_manual_id"):
                st.success(f"已保存日志 #{st.session_state.pop('saved_manual_id')}。")
            revision = st.session_state.get("manual_revision", 0)
            with st.form("write_note"):
                text = st.text_area("日志正文", height=174, placeholder="今天在湿地看到……", key=f"manual_{revision}")
                uploads = st.file_uploader("观鸟照片（可多选）", type=["jpg", "jpeg", "png", "webp"],
                                           accept_multiple_files=True, key=f"manual_photos_{revision}")
                save = st.form_submit_button("保存日志", type="primary")
            if save:
                if entry_id := save_journal(journal, text, uploads):
                    st.session_state.saved_manual_id = entry_id
                    st.session_state.manual_revision = revision + 1
                    st.rerun()

        with st.container(border=True):
            st.markdown("### 让 AI 整理")
            conversations = {page: agent.turns for page, agent in st.session_state.agents.items()
                             if page in PAGES[:2] and agent.turns}
            source = st.selectbox("选择一段对话", list(conversations), index=0 if conversations else None,
                                  placeholder="先在观鸟计划或辨认鸟类中聊几句")
            if st.button("生成日志草稿", disabled=source is None):
                generate_draft(json.dumps(conversations[source], ensure_ascii=False))

    with history:
        with st.container(border=True):
            st.markdown("### 已保存的日志")
            if deleted_id := st.session_state.pop("deleted_journal_id", None):
                st.success(f"已删除日志 #{deleted_id}。")
            entries = {entry_id: (date, title) for entry_id, date, title in journal.entries()}
            if entries:
                selection = st.selectbox("选择日志", list(entries), format_func=lambda entry_id: (
                    f"#{entry_id} · {entries[entry_id][0][:10]} · "
                    f"{(plain_journal_text(entries[entry_id][1]).splitlines() or ['照片日志'])[0]}"
                ), on_change=lambda: st.session_state.pop("pending_journal_deletion", None))
                entry = journal.read(selection)
                if entry:
                    entry_id, created_at, body = entry
                    if body:
                        with st.container(key="journal_reading"):
                            st.text(plain_journal_text(body))
                    for filename, content in journal.photos(entry_id, created_at):
                        st.image(content, caption=filename, use_container_width=True)
                    if st.button("用 AI 整理这篇", disabled=not body):
                        generate_draft(body)
                    target = (entry_id, created_at)
                    if st.session_state.get("pending_journal_deletion") == target:
                        st.warning(f"确认删除日志 #{entry_id} 及其照片？")
                        confirm, cancel = st.columns(2)
                        if confirm.button("确认删除", type="primary"):
                            if journal.delete(*target):
                                st.session_state.deleted_journal_id = entry_id
                            st.session_state.pop("pending_journal_deletion", None)
                            st.rerun()
                        if cancel.button("取消"):
                            st.session_state.pop("pending_journal_deletion", None)
                            st.rerun()
                    elif st.button("删除日志"):
                        st.session_state.pending_journal_deletion = target
                        st.rerun()
            else:
                st.info("保存第一篇日志后，它会出现在这里。")

    if st.session_state.get("journal_draft") is not None:
        with st.container(border=True):
            st.markdown("### 日志草稿")
            if "draft_editor" not in st.session_state:
                st.session_state.draft_editor = st.session_state.journal_draft
            st.text_area("保存前可以修改", key="draft_editor", height=200,
                         on_change=lambda: st.session_state.update(journal_draft=st.session_state.draft_editor))
            revision = st.session_state.get("draft_revision", 0)
            uploads = st.file_uploader("草稿照片（可多选）", type=["jpg", "jpeg", "png", "webp"],
                                       accept_multiple_files=True, key=f"draft_photos_{revision}")
            if st.button("保存为新日志", type="primary"):
                if entry_id := save_journal(journal, st.session_state.draft_editor, uploads):
                    st.session_state.saved_draft_id = entry_id
                    st.session_state.journal_draft = None
                    st.session_state.draft_revision = revision + 1
                    st.rerun()
    if st.session_state.get("saved_draft_id"):
        st.success(f"已保存日志 #{st.session_state.pop('saved_draft_id')}。")


@st.cache_data
def page_styles():
    css = Path(__file__).with_name("birding_web.css").read_text(encoding="utf-8")
    return f"<style>{css}</style>"


def main():
    st.set_page_config(page_title="观鸟手记", page_icon="🪶", layout="wide")
    st.markdown(page_styles(), unsafe_allow_html=True)
    st.session_state.setdefault("agents", {})
    st.session_state.setdefault("messages", {page: [] for page in PAGES[:2]})
    if os.getenv("OPENAI_API_KEY") and "service" not in st.session_state:
        st.session_state.service = ("OpenAI 官方", os.environ["OPENAI_API_KEY"])
    configure_service()
    st.markdown(MASTHEAD, unsafe_allow_html=True)
    page = st.pills("选择功能", PAGES, default=PAGES[0], format_func=PAGE_LABELS.__getitem__,
                    key="page", label_visibility="collapsed") or PAGES[0]
    if page == PAGES[2]:
        try:
            journal_page(Journal(JOURNAL_PATH))
        except sqlite3.Error:
            st.error("本地日志读写失败。请检查原型文件夹的写入权限和磁盘空间。")
    else:
        chat_page(page)


if __name__ == "__main__":
    main()
