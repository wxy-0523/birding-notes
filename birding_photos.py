"""根据鸟的学名查找有明确授权信息的 Wikimedia 参考照片。"""

import json
import re
from html import unescape
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def wiki_query(host, **params):
    query = urlencode({"action": "query", "format": "json", "formatversion": 2, **params})
    request = Request(f"https://{host}/w/api.php?{query}", headers={
        "User-Agent": "BirdingCompanion/1.0 (local educational species identification)",
    })
    with urlopen(request, timeout=8) as response:
        return json.load(response)["query"]["pages"]


def photo_search_url(scientific_name):
    return "https://commons.wikimedia.org/w/index.php?" + urlencode({
        "search": scientific_name, "title": "Special:MediaSearch", "type": "image",
    })


def bird_photo(scientific_name, common_name):
    scientific_name = " ".join(scientific_name.strip().split())
    if not re.fullmatch(r"[A-Z][a-z]{1,39} [a-z][a-z-]{1,39}", scientific_name):
        raise ValueError("请提供由属名和种名组成的学名。")
    fallback = {
        "name": common_name,
        "scientific_name": scientific_name,
        "search_url": photo_search_url(scientific_name),
    }
    try:
        articles = wiki_query("en.wikipedia.org", titles=scientific_name, redirects=1,
                              prop="pageimages", piprop="name", pilicense="free")
        filename = articles[0].get("pageimage", "")
        if not filename.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return fallback
        files = wiki_query("commons.wikimedia.org", titles=f"File:{filename}", prop="imageinfo",
                           iiprop="url|extmetadata", iiurlwidth=540,
                           iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl")
        info = files[0]["imageinfo"][0]
        metadata = info["extmetadata"]
        license_name = metadata["LicenseShortName"]["value"]
        if not license_name.startswith(("CC BY", "CC0")):
            return fallback
        credit = unescape(re.sub(r"<[^>]*>", "", metadata.get("Artist", {}).get("value", ""))).strip()
        if not credit and license_name.startswith("CC BY"):
            return fallback
        return {**fallback, "image_url": info["thumburl"], "source_url": info["descriptionurl"],
                "license_name": license_name, "license_url": metadata["LicenseUrl"]["value"], "credit": credit}
    except (OSError, KeyError, IndexError, ValueError):
        return fallback
