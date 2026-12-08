"""用本机 DINOv2 图像向量辨认参考库覆盖的鸭类。"""

import json
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from beijing_retrieval import NEGATED


ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "duck_vision_model" / "model.onnx"
REFERENCE_PATH = ROOT / "duck_references.json"
VECTOR_PATH = ROOT / "duck_vectors.npz"
IMAGE_MEAN = np.asarray([0.485, 0.456, 0.406], dtype=np.float32)
IMAGE_STD = np.asarray([0.229, 0.224, 0.225], dtype=np.float32)
MIN_SIMILARITY = 0.55
MIN_CONTROL_LEAD = 0.015
UNCERTAIN_CUE = re.compile(r"不是|不黄|没有|没看清|没看见|不确定|看不出|是否|是不是")


@lru_cache(maxsize=1)
def load_species():
    return json.loads((ROOT / "duck_species.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_visual_model():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(MODEL_PATH.read_bytes(), options, providers=["CPUExecutionProvider"])


def prepare_image(content):
    with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as original:
        rgb = ImageOps.exif_transpose(original).convert("RGB")
        # 保持长宽比，避免默认中心裁切截掉鸟的头或尾。
        square = ImageOps.pad(rgb, (224, 224), method=Image.Resampling.BICUBIC, color=(124, 116, 104))
    pixels = np.asarray(square, dtype=np.float32) / 255
    return ((pixels - IMAGE_MEAN) / IMAGE_STD).transpose(2, 0, 1)


def photo_vectors(images):
    model = load_visual_model()
    pixels = np.stack([prepare_image(content) for content in images])
    vectors = model.run(["last_hidden_state"], {"pixel_values": pixels})[0][:, 0, :]
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


@lru_cache(maxsize=1)
def load_references():
    records = json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))
    with np.load(VECTOR_PATH, allow_pickle=False) as archive:
        vectors = archive["vectors"]
        ids = archive["photo_ids"].tolist()
    if vectors.shape != (len(records), 384) or ids != [record["photo_id"] for record in records]:
        raise ValueError("鸭类样本与向量索引未对齐。")
    return records, vectors


def candidates_for_vector(query, records, vectors):
    scores = vectors @ query
    species = load_species()
    neighbors = {}
    control_score = -1.0
    for score, record in zip(scores, records, strict=True):
        taxon = record["scientific_name"]
        if taxon in species:
            neighbors.setdefault(taxon, []).append((float(score), record))
        else:
            control_score = max(control_score, float(score))

    candidates = []
    for taxon, samples in neighbors.items():
        best = sorted(samples, key=lambda sample: sample[0], reverse=True)[:2]
        similarity = 0.8 * best[0][0] + 0.2 * best[-1][0]
        candidates.append({"scientific_name": taxon, "similarity": similarity,
                           "name": species[taxon]["name"], "tip": species[taxon]["tip"],
                           "guide_url": species[taxon]["source"], "reference": best[0][1]})
    candidates.sort(key=lambda item: item["similarity"], reverse=True)
    return candidates, control_score


def identify_duck_photo(content):
    records, vectors = load_references()
    query = photo_vectors([content])[0]
    candidates, control_score = candidates_for_vector(query, records, vectors)
    strongest = candidates[0]["similarity"]
    if strongest < MIN_SIMILARITY or strongest - control_score < MIN_CONTROL_LEAD:
        return []
    return [item for item in candidates[:3] if item["similarity"] >= strongest - 0.19]


def order_by_observation(candidates, description):
    species = load_species()

    def rank(candidate):
        rules = species[candidate["scientific_name"]]["cues"]
        matches = sum(any(not NEGATED.search(description[:match.start()]) and not UNCERTAIN_CUE.search(match[0])
                          for match in re.finditer(rule, description)) for rule in rules)
        return candidate["similarity"] + 0.10 * matches

    return sorted(candidates, key=rank, reverse=True)
