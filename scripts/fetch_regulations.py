"""Fetch Tier 1 regulations from official portals with local data/raw/ fallback."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import httpx

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from clean_regulation import check_article_continuity, clean_regulation_text  # noqa: E402

REGULATIONS: list[dict[str, Any]] = [
    {
        "filename": "01_data_security_law.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "dsl_2021",
            "doc_name": "中华人民共和国数据安全法",
            "doc_number": "中华人民共和国主席令第八十四号",
            "issuer": "全国人大",
            "domain": "通用/金融",
            "category": "法律",
            "effective_date": "2021-09-01",
            "status": "现行有效",
            "source_url": "https://www.gjbmj.gov.cn/n1/2025/0912/c461013-40562879.html",
        },
        "fetch_urls": [
            "https://www.gjbmj.gov.cn/n1/2025/0912/c461013-40562879.html",
            "https://www.gjbmj.gov.cn/n1/2026/0911/c462638-40797231.html",
        ],
    },
    {
        "filename": "02_personal_information_protection_law.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "pipl_2021",
            "doc_name": "中华人民共和国个人信息保护法",
            "doc_number": "中华人民共和国主席令第九十一号",
            "issuer": "全国人大",
            "domain": "通用/金融",
            "category": "法律",
            "effective_date": "2021-11-01",
            "status": "现行有效",
            "source_url": "https://www.gjbmj.gov.cn/n1/2021/0903/c409088-32217039.html",
        },
        "fetch_urls": [
            "https://www.gjbmj.gov.cn/n1/2021/0903/c409088-32217039.html",
        ],
    },
    {
        "filename": "03_network_data_security_regulation.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "ndsr_2024",
            "doc_name": "网络数据安全管理条例",
            "doc_number": "中华人民共和国国务院令第790号",
            "issuer": "国务院",
            "domain": "通用/金融",
            "category": "行政法规",
            "effective_date": "2025-01-01",
            "status": "现行有效",
            "source_url": "https://www.gov.cn/zhengce/zhengceku/202409/content_6977767.htm",
        },
        "fetch_urls": [
            "https://www.gov.cn/zhengce/zhengceku/202409/content_6977767.htm",
            "https://www.gov.cn/zhengce/content/202409/content_6977766.htm",
        ],
    },
    {
        "filename": "04_nfra_banking_insurance_data_security.md",
        "raw_ext": ".json",
        "metadata": {
            "doc_id": "nfra_ds_2024",
            "doc_name": "银行保险机构数据安全管理办法",
            "doc_number": "金规〔2024〕24号",
            "issuer": "国家金融监督管理总局",
            "domain": "银行保险",
            "category": "部门规章",
            "effective_date": "2024-12-27",
            "status": "现行有效（同时废止银保监办发〔2022〕118号）",
            "source_url": "https://www.nfra.gov.cn/cn/view/pages/governmentDetail.html?docId=1192311&itemId=861&generaltype=1",
        },
        "fetch_urls": [
            "https://www.nfra.gov.cn/cbircweb/DocInfo/SelectByDocId?docId=1192311",
        ],
    },
    {
        "filename": "05_cbirc_banking_data_governance.md",
        "raw_ext": ".json",
        "metadata": {
            "doc_id": "cbirc_dg_2018",
            "doc_name": "银行业金融机构数据治理指引",
            "doc_number": "银保监发〔2018〕22号",
            "issuer": "原银保监会",
            "domain": "银行业",
            "category": "规范性文件",
            "effective_date": "2018-05-21",
            "status": "现行有效",
            "source_url": "https://www.nfra.gov.cn/cn/view/pages/ItemDetail.html?docId=179901",
        },
        "fetch_urls": [
            "https://www.nfra.gov.cn/cbircweb/DocInfo/SelectByDocId?docId=179901",
        ],
    },
    {
        "filename": "06_pboc_data_security_measures.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "pboc_ds_2025",
            "doc_name": "中国人民银行业务领域数据安全管理办法",
            "doc_number": "中国人民银行令〔2025〕第3号",
            "issuer": "中国人民银行",
            "domain": "金融业",
            "category": "部门规章",
            "effective_date": "2025-06-30",
            "status": "现行有效",
            "source_url": "http://www.pbc.gov.cn/tiaofasi/144941/144957/5702602/index.html",
        },
        "fetch_urls": [
            "http://www.pbc.gov.cn/tiaofasi/144941/144957/5702602/index.html",
            "https://finance.sina.com.cn/roll/2025-05-09/doc-inevyhfv9149404.shtml",
        ],
    },
    {
        "filename": "07_cac_cross_border_data_flow.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "cac_cbdf_2024",
            "doc_name": "促进和规范数据跨境流动规定",
            "doc_number": "国家互联网信息办公室令第16号",
            "issuer": "国家网信办",
            "domain": "通用/金融",
            "category": "部门规章",
            "effective_date": "2024-03-22",
            "status": "现行有效",
            "source_url": "https://www.cac.gov.cn/2024-03/22/c_1712776611775634.htm",
        },
        "fetch_urls": [
            "https://www.cac.gov.cn/2024-03/22/c_1712776611775634.htm",
            "https://xinwen.bjd.com.cn/content/s65fd7696e4b01e989cf15e9f.html?innerId=1",
        ],
    },
    {
        "filename": "08_cybersecurity_law_2025.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "csl_2025",
            "doc_name": "中华人民共和国网络安全法（2025年修正）",
            "doc_number": "中华人民共和国主席令第六十一号（修改决定）",
            "issuer": "全国人大",
            "domain": "通用/金融",
            "category": "法律",
            "effective_date": "2026-01-01",
            "status": "现行有效（2025年修正版）",
            "source_url": "https://www.cac.gov.cn/2025-12/29/c_1768735112911946.htm",
        },
        "fetch_urls": [
            "https://www.cac.gov.cn/2025-12/29/c_1768735112911946.htm",
        ],
    },
    {
        "filename": "09_pboc_consumer_protection.md",
        "raw_ext": ".html",
        "metadata": {
            "doc_id": "pbc_consumer_2020",
            "doc_name": "中国人民银行金融消费者权益保护实施办法",
            "doc_number": "中国人民银行令〔2020〕第5号",
            "issuer": "中国人民银行",
            "domain": "金融业",
            "category": "部门规章",
            "effective_date": "2020-11-01",
            "status": "现行有效",
            "source_url": "https://www.gov.cn/gongbao/content/2020/content_5567753.htm",
        },
        "fetch_urls": [
            "https://www.gov.cn/gongbao/content/2020/content_5567753.htm",
        ],
    },
]

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/json,*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _decode_bytes(raw_bytes: bytes) -> str:
    """Decode downloaded HTML/JSON bytes supporting UTF-8 and GB18030/GB2312."""
    head_ascii = raw_bytes[:2048].decode("ascii", errors="ignore")
    if re.search(r"charset\s*=\s*['\"]?\s*(?:gb2312|gbk|gb18030)", head_ascii, re.IGNORECASE):
        return raw_bytes.decode("gb18030", errors="replace")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("gb18030", errors="replace")


def _find_local_raw(raw_dir: Path, spec: dict[str, Any]) -> Path | None:
    """Locate an existing raw fallback file under data/raw/."""
    doc_id = spec["metadata"]["doc_id"]
    stem = Path(spec["filename"]).stem
    for base in (doc_id, stem):
        for ext in (".json", ".html", ".htm", ".txt", ".md"):
            candidate = raw_dir / f"{base}{ext}"
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
    return None


def _download_raw(urls: list[str], timeout: float = 15.0) -> tuple[bytes, str] | None:
    """Try official and fallback URLs via httpx, returning raw bytes and source URL."""
    with httpx.Client(headers=_HEADERS, timeout=timeout, follow_redirects=True) as client:
        for url in urls:
            try:
                resp = client.get(url)
                if resp.status_code == 200 and len(resp.content) > 500:
                    return resp.content, url
                print(f"  [warn] HTTP {resp.status_code} from {url}", file=sys.stderr)
            except Exception as exc:
                print(f"  [warn] Fetch failed for {url}: {exc}", file=sys.stderr)
    return None


def process_regulation(
    spec: dict[str, Any],
    raw_dir: Path,
    out_dir: Path,
    local_only: bool = False,
) -> tuple[bool, str]:
    """Fetch (or load local) raw regulation text, clean it, and write Markdown."""
    meta = spec["metadata"]
    doc_id = meta["doc_id"]
    raw_text: str | None = None
    origin = ""

    if not local_only:
        downloaded = _download_raw(spec["fetch_urls"])
        if downloaded is not None:
            raw_bytes, origin = downloaded
            raw_path = raw_dir / f"{doc_id}{spec['raw_ext']}"
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(raw_bytes)
            raw_text = _decode_bytes(raw_bytes)

    if raw_text is None:
        local_path = _find_local_raw(raw_dir, spec)
        if local_path is not None:
            raw_text = _decode_bytes(local_path.read_bytes())
            origin = f"local:{local_path.as_posix()}"

    if raw_text is None:
        return False, f"{doc_id}: failed to fetch online and no local file in {raw_dir}"

    cleaned_md = clean_regulation_text(raw_text, meta)
    continuity = check_article_continuity(cleaned_md)
    out_path = out_dir / spec["filename"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(cleaned_md, encoding="utf-8")

    article_count = len(re.findall(r"^\*\*第[^\n*]+条\*\*", cleaned_md, re.MULTILINE))
    if not continuity["ok"]:
        print(
            f"  [warn] {doc_id}: article continuity issue: {continuity}",
            file=sys.stderr,
        )
    return True, f"{doc_id} -> {out_path.name} ({article_count} articles, continuity_ok={continuity['ok']}, from {origin})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch and clean Tier 1 regulations.")
    parser.add_argument("--only", nargs="+", help="Process only the specified doc_id(s).")
    parser.add_argument("--raw-dir", default=str(PROJECT_ROOT / "data" / "raw"), help="Raw download cache dir.")
    parser.add_argument("--out-dir", default=str(PROJECT_ROOT / "data" / "regulations"), help="Cleaned Markdown output dir.")
    parser.add_argument("--local-only", action="store_true", help="Skip network fetches and read from raw-dir only.")
    args = parser.parse_args(argv)

    raw_dir = Path(args.raw_dir)
    out_dir = Path(args.out_dir)
    only_set = set(args.only) if args.only else None

    targets = [s for s in REGULATIONS if only_set is None or s["metadata"]["doc_id"] in only_set]
    if not targets:
        print(f"No matching doc_id in {sorted(only_set or [])}", file=sys.stderr)
        return 1

    all_ok = True
    for spec in targets:
        ok, msg = process_regulation(spec, raw_dir=raw_dir, out_dir=out_dir, local_only=args.local_only)
        print(("[OK] " if ok else "[ERR] ") + msg)
        if not ok:
            all_ok = False

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
