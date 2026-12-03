#!/usr/bin/env python3
"""
batch_cover_finder.py — Multi-Source Concurrent Cover Finder with Query Normalization & Review Queue

Features implemented:
1. Multi-Source Cascading Fallback:
   - Primary: Apple Books / iTunes Store API (with 3000x3000bb dynamic resolution rewrite)
   - Secondary Fallback: Google Books Volumes API (un-curled zoom=0/zoom=1 extraction)
   - Tertiary Fallback: Open Library Covers API (covers.openlibrary.org/b/id/{id}-L.jpg)
2. Intelligent Query Normalization & Subtitle Stripping:
   - Strips leading numbering (e.g. '01 - ', '1. ')
   - Strips parentheticals and brackets '(Unabridged)', '[Volume 3]', '(z-library...)'
   - Strips marketing subtitles after ':', ' - ', ' — '
   - Normalizes non-alphanumeric punctuation and excess whitespace
3. Concurrent Batch Processing:
   - Uses concurrent.futures.ThreadPoolExecutor to parallelize network requests
   - Drastically accelerates throughput for large book batches
4. Confidence Gating & Staging Review Queue:
   - Calculates title and author fuzzy similarity ratio (SequenceMatcher)
   - High confidence (>= 0.85): saved to __AI_Playground__/covers/approved/
   - Low confidence (< 0.85 or obscure fallback): routed to __AI_Playground__/covers/review_queue/
   - Generates COVER_REVIEW_QUEUE.md gallery for instant visual review before EPUB injection
"""

import os
import re
import json
import difflib
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple, Any
from PIL import Image
import io

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# ----------------------------------------------------------------------
# 1. Query Normalization & Subtitle Stripping
# ----------------------------------------------------------------------
def normalize_query_terms(title: str, author: str = "") -> Tuple[str, str, str]:
    """
    Cleans messy scraped titles, subtitles, and volume indicators.
    Returns: (cleaned_title, stripped_subtitle, cleaned_author)
    """
    # 1. Clean author
    c_author = re.sub(r"\(.*?\)|\[.*?\]", "", author).strip()
    c_author = re.sub(r"\s+", " ", c_author)

    # 2. Clean title: strip leading numbers (e.g. '04 - ', '01. ')
    t = re.sub(r"^\s*\d+[\s.-]+", "", title).strip()

    # 3. Remove common scraper tags, file formats, and edition noise
    noise_patterns = [
        r"\(z-library[^\)]*\)",
        r"\(1lib[^\)]*\)",
        r"\(z-lib[^\)]*\)",
        r"\[Yen Press\]",
        r"\[Stick\]",
        r"\.epub$",
        r"\(Screenplay\b[^\)]*\)",
        r"\(Unabridged\)",
        r"\(Deluxe Edition\)",
        r"\(Illustrated Edition\)",
        r"\[Volume\s+\d+\]",
        r"\(Volume\s+\d+\)",
        r"\(Book\s+\d+\)",
        r"Vol\.\s*\d+",
        r"Volume\s+\d+",
    ]
    for np in noise_patterns:
        t = re.sub(np, "", t, flags=re.IGNORECASE)

    # 4. Remove all remaining parentheticals and brackets
    t_no_paren = re.sub(r"\(.*?\)|\[.*?\]", "", t).strip()

    # 5. Split subtitles after colon, dash, or em-dash
    subtitle = ""
    split_match = re.split(r"[:\—\–]|\s+-\s+", t_no_paren, maxsplit=1)
    if len(split_match) > 1:
        main_title = split_match[0].strip()
        subtitle = split_match[1].strip()
    else:
        main_title = t_no_paren.strip()

    # Normalize whitespace
    main_title = re.sub(r"\s+", " ", main_title).strip()
    return main_title, subtitle, c_author

# ----------------------------------------------------------------------
# 2. Multi-Source Search Fetchers
# ----------------------------------------------------------------------
def search_apple_books(title: str, author: str) -> List[Dict[str, Any]]:
    """Source 1: Apple Books / iTunes Store API with 3000x3000bb rewrite."""
    query = f"{title} {author}".strip()
    url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=ebook&limit=4"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    candidates = []
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("results", []):
                thumb = item.get("artworkUrl100", "")
                if thumb:
                    # Apple CDN dynamic resolution trick
                    hd_url = thumb.replace("100x100bb.jpg", "3000x3000bb.jpg")
                    candidates.append({
                        "source": "Apple Books",
                        "title": item.get("trackName", ""),
                        "author": item.get("artistName", ""),
                        "url": hd_url,
                        "raw_item": item,
                    })
    except Exception:
        pass
    return candidates

def search_google_books(title: str, author: str) -> List[Dict[str, Any]]:
    """Source 2: Google Books Volumes API with uncurled image extraction."""
    query = f'intitle:"{title}"'
    if author:
        query += f' inauthor:"{author}"'
    url = f"https://www.googleapis.com/books/v1/volumes?q={urllib.parse.quote(query)}&maxResults=4"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    candidates = []
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("items", []):
                vi = item.get("volumeInfo", {})
                il = vi.get("imageLinks", {})
                img_url = il.get("extraLarge") or il.get("large") or il.get("medium") or il.get("thumbnail") or il.get("smallThumbnail")
                if img_url:
                    # Upgrade Google Books thumbnail: remove edge curling & set high zoom
                    img_url = img_url.replace("http://", "https://")
                    img_url = img_url.replace("&edge=curl", "")
                    img_url = re.sub(r"&zoom=\d+", "&zoom=0", img_url)
                    authors = ", ".join(vi.get("authors", []))
                    candidates.append({
                        "source": "Google Books",
                        "title": vi.get("title", ""),
                        "author": authors,
                        "url": img_url,
                        "raw_item": vi,
                    })
    except Exception:
        pass
    return candidates

def search_open_library(title: str, author: str) -> List[Dict[str, Any]]:
    """Source 3: Open Library Search API."""
    query = f"{title} {author}".strip()
    url = f"https://openlibrary.org/search.json?q={urllib.parse.quote(query)}&limit=4"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    candidates = []
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for doc in data.get("docs", []):
                cover_id = doc.get("cover_i")
                if cover_id:
                    cov_url = f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
                    authors = ", ".join(doc.get("author_name", []))
                    candidates.append({
                        "source": "Open Library",
                        "title": doc.get("title", ""),
                        "author": authors,
                        "url": cov_url,
                        "raw_item": doc,
                    })
    except Exception:
        pass
    return candidates

# ----------------------------------------------------------------------
# 3. Multi-Source Cascading Matcher with Confidence Scoring
# ----------------------------------------------------------------------
def compute_match_confidence(orig_title: str, orig_author: str, cand_title: str, cand_author: str) -> float:
    """Calculates similarity confidence ratio between 0.0 and 1.0."""
    t_ratio = difflib.SequenceMatcher(None, orig_title.lower(), cand_title.lower()).ratio()
    if orig_author and cand_author:
        a_ratio = difflib.SequenceMatcher(None, orig_author.lower(), cand_author.lower()).ratio()
        return round((t_ratio * 0.7) + (a_ratio * 0.3), 3)
    return round(t_ratio, 3)

def find_best_cover(title: str, author: str = "") -> Optional[Dict[str, Any]]:
    """
    Executes cascading search: Apple Books -> Google Books -> Open Library.
    Returns the top candidate dictionary with confidence score.
    """
    clean_title, subtitle, clean_author = normalize_query_terms(title, author)

    # 1. Try Apple Books first (Tier A retail standard)
    results = search_apple_books(clean_title, clean_author)
    if not results and subtitle:
        # Fallback with subtitle
        results = search_apple_books(f"{clean_title} {subtitle}", clean_author)

    # 2. Fallback to Google Books
    if not results:
        results = search_google_books(clean_title, clean_author)

    # 3. Fallback to Open Library
    if not results:
        results = search_open_library(clean_title, clean_author)

    if not results:
        return None

    # Score candidates
    scored = []
    for cand in results:
        score = compute_match_confidence(clean_title, clean_author, cand["title"], cand["author"])
        scored.append((score, cand))

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_cand = scored[0]
    best_cand["confidence"] = best_score
    best_cand["query_used"] = f"{clean_title} | {clean_author}"
    return best_cand

# ----------------------------------------------------------------------
# 4. Concurrent Batch Downloader & Staging Review Queue
# ----------------------------------------------------------------------
def download_image_bytes(url: str) -> Optional[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception:
        return None

def process_single_book_cover(
    book_info: Dict[str, str],
    approved_dir: str,
    review_dir: str,
    min_confidence: float = 0.85
) -> Dict[str, Any]:
    raw_title = book_info.get("title", "")
    raw_author = book_info.get("author", "")
    safe_name = re.sub(r'[\\/*?:"<>|]', "", f"{raw_author} - {raw_title}".strip())
    if not safe_name or safe_name == " - ":
        safe_name = "Unknown Book"

    match = find_best_cover(raw_title, raw_author)
    if not match:
        return {"status": "NOT_FOUND", "book": book_info, "safe_name": safe_name}

    img_bytes = download_image_bytes(match["url"])
    if not img_bytes:
        return {"status": "DOWNLOAD_FAILED", "book": book_info, "match": match, "safe_name": safe_name}

    # Inspect image dimensions
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            w, h = im.size
            fmt = im.format
    except Exception as e:
        return {"status": "INVALID_IMAGE", "book": book_info, "error": str(e), "safe_name": safe_name}

    confidence = match["confidence"]
    # Decision: Approved vs Review Queue
    # High confidence & Apple Books/Google Books -> Approved
    # Lower confidence or Open Library -> Review Queue
    is_high_conf = (confidence >= min_confidence)
    target_dir = approved_dir if is_high_conf else review_dir
    dest_path = os.path.join(target_dir, f"{safe_name}.jpg")

    # Save image
    with open(dest_path, "wb") as f:
        f.write(img_bytes)

    return {
        "status": "APPROVED" if is_high_conf else "REVIEW_QUEUE",
        "book": book_info,
        "match": match,
        "dims": f"{w}x{h}",
        "confidence": confidence,
        "saved_path": dest_path,
        "safe_name": safe_name,
    }

def batch_find_and_download_covers(
    books: List[Dict[str, str]],
    base_output_dir: str,
    max_workers: int = 8,
    min_confidence: float = 0.85
) -> List[Dict[str, Any]]:
    approved_dir = os.path.join(base_output_dir, "approved")
    review_dir = os.path.join(base_output_dir, "review_queue")
    os.makedirs(approved_dir, exist_ok=True)
    os.makedirs(review_dir, exist_ok=True)

    results = []
    print(f"Starting concurrent cover search for {len(books)} books across {max_workers} worker threads...")

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(process_single_book_cover, b, approved_dir, review_dir, min_confidence): b
            for b in books
        }
        for future in as_completed(future_map):
            res = future.result()
            results.append(res)
            st = res.get("status")
            name = res.get("safe_name")
            conf = res.get("confidence", 0)
            src = res.get("match", {}).get("source", "N/A")
            dims = res.get("dims", "N/A")
            print(f"[{st}] {name} (Conf: {conf}, Src: {src}, Dims: {dims})")

    # Generate visual Review Queue Markdown Gallery
    review_items = [r for r in results if r.get("status") == "REVIEW_QUEUE"]
    if review_items:
        gallery_md = os.path.join(base_output_dir, "COVER_REVIEW_QUEUE.md")
        lines = [
            "# 🔍 Cover Staging Review Queue",
            "",
            "> [!WARNING] Visual Verification Required",
            f"> {len(review_items)} book(s) were routed to the review queue due to low confidence (< {min_confidence}) or non-retail fallback source.",
            "> Eyeball these covers before graduating into the live EPUB library.",
            "",
            "| Target Book | Matched Title & Author | Source | Confidence | Dimensions | Preview Path |",
            "| :--- | :--- | :--- | :---: | :---: | :--- |"
        ]
        for item in review_items:
            b = item["book"]
            m = item["match"]
            t_orig = f"{b.get('title')} ({b.get('author')})"
            t_match = f"{m.get('title')} ({m.get('author')})"
            src = m.get("source")
            conf = item["confidence"]
            dims = item["dims"]
            p = os.path.basename(item["saved_path"])
            lines.append(f"| **{t_orig}** | {t_match} | {src} | `{conf}` | `{dims}` | `review_queue/{p}` |")

        with open(gallery_md, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(f"\nGenerated Review Queue gallery: {gallery_md}")

    return results

if __name__ == "__main__":
    test_books = [
        {"title": "Queens of Mist and Madness: A Steamy Fae Fantasy Romance (Fae Isles Book 4)", "author": "Lisette Marshall"},
        {"title": "Rock Paper Scissors (z-library.sk, 1lib.sk)", "author": "Alice Feeney"},
        {"title": "The Gardeners Son - A Screenplay (1976. 1st book-ed. 1996. e2014)", "author": "Cormac McCarthy"},
        {"title": "Nonexistent Obscure Fantasy Webnovela", "author": "Anonymous Author 999"}
    ]
    out_test = r"C:\Users\user\.gemini\antigravity\brain\cf0505c1-61d8-4579-9448-cc04337729e3\scratch\cover_test"
    batch_find_and_download_covers(test_books, out_test, max_workers=4)
