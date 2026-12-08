"""在本机用中文 BGE 向量检索北京鸟类的外观和生态片段。"""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
MODEL_DIR = APP_DIR / "embedding_model"
INDEX_PATH = APP_DIR / "beijing_vectors.npz"
CHECKLIST_PATH = APP_DIR / "beijing_checklist.json"
NOTES_PATH = APP_DIR / "beijing_field_notes.json"
SEASON_NAMES = {"R": "留鸟", "S": "夏候鸟", "W": "冬候鸟", "P": "过境鸟", "V": "迷鸟", "O": "其他（放生或逃逸等）"}
STATUS_MONTHS = {"S": {4, 5, 6, 7, 8, 9}, "P": {3, 4, 5, 8, 9, 10, 11}, "W": {11, 12, 1, 2, 3}}
HABITATS = (
    ("湖", "湿地", "水边", "浅水", "池塘", "河", "水面", "水库", "芦苇"),
    ("山", "树林", "林地", "树冠", "灌丛"),
    ("草地", "草坪", "开阔地", "农田"),
    ("建筑", "居民区", "屋檐", "楼", "古建"),
)
BEIJING_SITES = re.compile(
    r"北京(?![东西南北]?路|时间|名字|雨燕)|^(?:beijing|peking)(?=\b|[，,])|"
    r"^(?:海淀|丰台|石景山|门头沟|房山|顺义|昌平|大兴|怀柔|密云|平谷|延庆)(?:区|$)|"
    r"(?:颐和园|圆明园|天坛公园|玉渊潭|奥林匹克森林公园|奥森|野鸭湖|汉石桥湿地|沙河水库)"
)
PLACE_WORDS = re.compile(r"市|省|区|县|公园|湿地|湖|河|馆|山|学校|大学|北京|上海|杭州|深圳|广州|天津|成都|西安|重庆|南京|长春")
GENERIC_PLACES = re.compile(r"(?:附近的?|一个|一片|一处|某个)?(?:公园|湖|河|水库|池塘|树林|湿地|山|芦苇|水|浅水)(?:边|里|上|旁|旁边|附近|上空|岸边|里头|岸)?")
NEGATED = re.compile(r"(?:不是|不像|排除|没有|没看清|没看到|没看见|未见|看不出)\s*$")


def classify_location(place):
    place = place.strip().casefold()
    if not place:
        return "unknown"
    return "beijing" if BEIJING_SITES.search(place) else "outside"


def location_in_description(text):
    match = re.search(r"(?:在|于|坐标[：:]?)[ \t]*([^，。；、,\n]{1,35})", text)
    if not match:
        return ""
    return re.split(r"(?:看[到见]|遇到|遇见|拍[到下]|发现|观察到|\d{1,2}\s*月)", match[1], maxsplit=1)[0].strip()


def collect_observation(place, month, description, previous=None):
    previous = previous or {}
    explicit_place = place.strip()
    inferred_place = location_in_description(description)
    broad_habitat = GENERIC_PLACES.fullmatch(inferred_place)
    identified_place = BEIJING_SITES.search(inferred_place) or PLACE_WORDS.search(inferred_place)
    if previous.get("place") and not explicit_place and (broad_habitat or not identified_place):
        # 补充「在水边」等细节时，沿用已给出的城市。
        inferred_place = previous["place"]
    place = explicit_place or inferred_place
    matched_month = re.search(r"(?<!\d)(1[0-2]|0?[1-9])\s*月", description)
    if not month and matched_month:
        month = int(matched_month[1])
    if not month and place == previous.get("place"):
        month = previous.get("month")
    return {"place": place, "month": month}


def corpus_signature():
    return hashlib.sha256(CHECKLIST_PATH.read_bytes() + NOTES_PATH.read_bytes() + b"bge-small-zh-int8-v2").hexdigest()


@lru_cache(maxsize=1)
def load_notes():
    return json.loads(NOTES_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_corpus():
    checklist = json.loads(CHECKLIST_PATH.read_text(encoding="utf-8"))
    notes = load_notes()
    detailed = {item["name"]: item for item in notes["birds"]}
    birds, chunks = [], []
    for listed in checklist["birds"]:
        bird = dict(listed)
        detail = detailed.get(bird["name"])
        bird["status"] = "、".join(SEASON_NAMES[code] for code in listed["status"].split("/"))
        bird["source"] = checklist["source"]
        bird["status_codes"] = listed["status"].split("/")
        if detail:
            for key in ("appearance", "habitat", "aliases"):
                bird[key] = detail.get(key, [] if key == "aliases" else "")
            bird["feature_sources"] = [notes["sources"][key] for key in detail["sources"]]
            bird["cues"] = notes.get("cues", {}).get(bird["name"], [])
            if "distinguish" in detail:
                bird["distinguish"] = detail["distinguish"]
            name = f"{bird['name']} {bird['scientific_name']} {' '.join(bird['aliases'])}"
            chunks.append((len(birds), "appearance", f"{name}。外观与辨认特征：{bird['appearance']}"))
            chunks.append((len(birds), "habitat", f"{name}。栖息地与行为：{bird['habitat']}"))
        birds.append(bird)
    if set(detailed) - {bird["name"] for bird in birds}:
        raise ValueError("北京鸟类特征条目与名录未对齐。")
    return birds, chunks


@lru_cache(maxsize=1)
def embedding_model():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    # 从字节加载可避开部分 Windows ONNX Runtime 版本的非 ASCII 路径问题。
    session = ort.InferenceSession((MODEL_DIR / "model.onnx").read_bytes(), options,
                                   providers=["CPUExecutionProvider"])
    return tokenizer, session


def embed(texts):
    import numpy as np

    tokenizer, session = embedding_model()
    tokens = tokenizer.encode_batch(texts)
    fields = {
        "input_ids": np.asarray([item.ids for item in tokens], dtype=np.int64),
        "attention_mask": np.asarray([item.attention_mask for item in tokens], dtype=np.int64),
        "token_type_ids": np.asarray([item.type_ids for item in tokens], dtype=np.int64),
    }
    output = session.run(None, {arg.name: fields[arg.name] for arg in session.get_inputs()})[0]
    vectors = output[:, 0].astype(np.float32)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


def make_vectors(chunks):
    import numpy as np

    texts = [part for _, _, part in chunks]
    return np.vstack([embed(texts[start:start + 16]) for start in range(0, len(texts), 16)])


@lru_cache(maxsize=1)
def load_vectors():
    import numpy as np

    _, chunks = load_corpus()
    try:
        with np.load(INDEX_PATH, allow_pickle=False) as index:
            vectors = index["vectors"]
            if index["signature"].item() == corpus_signature() and vectors.shape == (len(chunks), 512):
                return vectors
    except (OSError, KeyError, ValueError):
        pass
    return make_vectors(chunks)


def write_index():
    import numpy as np

    _, chunks = load_corpus()
    np.savez_compressed(INDEX_PATH, signature=corpus_signature(), vectors=make_vectors(chunks))


def named_match(text, birds):
    matches = []
    folded = text.casefold()
    for bird in birds:
        names = (bird["name"], bird["scientific_name"], *bird.get("aliases", []))
        for name in names:
            # 名称中较短的别名不能盖过同位置的完整名称。
            for match in re.finditer(re.escape(name.casefold()), folded):
                negated = bool(NEGATED.search(text[:match.start()]))
                matches.append((match.start(), match.end(), bird, negated))
    found, spans = {}, []
    for start, end, bird, negated in sorted(matches, key=lambda match: match[0] - match[1]):
        if all(start >= other_end or end <= other_start for other_start, other_end in spans):
            if not negated:
                found[bird["name"]] = bird
            spans.append((start, end))
    return list(found.values())


def score_context(bird, month, habitats):
    status = bird["status_codes"]
    seasonal = bool(month and ("R" in status or any(month in STATUS_MONTHS.get(code, ()) for code in status)))
    habitat = any(any(term in bird.get("habitat", "") for term in group) for group in habitats)
    return 0.012 * seasonal + 0.016 * habitat


def cue_count(text, cues):
    return sum(any(not NEGATED.search(text[:match.start()]) for match in re.finditer(cue, text))
               for cue in cues)


def retrieve_beijing(description, month=None, previous=""):
    birds, chunks = load_corpus()
    named = named_match(description, birds)
    tentative = re.search(r"可能是|看着像|长得像|看起来像|是不是|像是|不确定|会不会是", description)
    if named and (len(named) > 1 or not tentative):
        return {"birds": named[:3], "sufficient": all("appearance" in bird for bird in named[:3]), "method": "鸟名匹配"}

    text = " ".join((description.strip(), previous.strip()[:180]))
    comparison = next((group for group in load_notes().get("comparisons", [])
                       if cue_count(text, group["shared_cues"]) >= 2
                       and not cue_count(text, group["diagnostic_cues"])), None)
    if len(re.sub(r"[^\w]", "", text)) < 7 and comparison is None:
        return {"birds": named[:3], "sufficient": False, "method": "描述太短"}

    query = embed([f"为这个句子生成表示以用于检索相关文章：{text[:650]}"])[0]
    scores = load_vectors() @ query
    habitats = [group for group in HABITATS if any(term in text for term in group)]
    best_by_bird = {}
    for (index, section, _), score in zip(chunks, scores, strict=True):
        if section == "habitat":
            score -= 0.055
        best_by_bird[index] = max(float(score), best_by_bird.get(index, -1))
    cues = {index: cue_count(text, birds[index].get("cues", [])) for index in best_by_bird}
    combined = {index: score + score_context(birds[index], month, habitats) + 0.075 * cues[index]
                for index, score in best_by_bird.items()}
    ranked = sorted(combined, key=combined.get, reverse=True)
    if comparison:
        candidates = [birds[index] for index in ranked if birds[index]["name"] in comparison["birds"]]
        return {"birds": candidates[:3], "sufficient": False, "method": "向量检索与相似种对照",
                "question": comparison["question"]}
    best, runner_up = ranked[:2]
    semantic_strength = best_by_bird[best]
    lead = combined[best] - combined[runner_up]
    strong_traits = cues[best] >= 2 and semantic_strength >= 0.58
    strong_vector = cues[best] >= 1 and semantic_strength >= 0.72
    strength = lead >= 0.075 and (strong_traits or strong_vector)
    window = 0.065 if strength else 0.135
    matches = [birds[index] for index in ranked if combined[index] >= max(0.58, combined[best] - window)
               and (strength or cues[index] or best_by_bird[index] >= 0.67)][:3]
    if named:
        matches = list({bird["name"]: bird for bird in [*named, *matches]}.values())[:3]
        strength = False
    return {"birds": matches, "sufficient": strength, "method": "向量检索"}


def evidence_text(birds):
    return json.dumps([{key: value for key, value in bird.items() if key not in ("status_codes", "aliases", "cues")}
                       for bird in birds], ensure_ascii=False)


if __name__ == "__main__":
    write_index()
