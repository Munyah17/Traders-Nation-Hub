import base64
import hashlib
import io
import ipaddress
import json
import re
import socket
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests

from ..config import DATA_DIR
from ..db import execute, rows
from .market_data import upsert_economic_events, upsert_macro_values, upsert_market_bars, utc_iso

KNOWLEDGE_DIR = DATA_DIR / "knowledge"
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_LINK_BYTES = 2 * 1024 * 1024
MAX_EXTRACTED_CHARS = 200_000
MAX_STRUCTURED_ROWS = 100_000
REQUEST_TIMEOUT = 15
USER_AGENT = "MoneyMoreResearch/0.1 (local user-supplied research material)"

DATA_ROLES = {"auto", "market-bars", "macro-series", "economic-events", "reference"}
TEXT_EXTENSIONS = {".csv", ".tsv", ".txt", ".md", ".json"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

COLUMN_ALIASES = {
    "timestamp": {"timestamp", "datetime", "time_stamp", "bar_time", "time_utc", "datetime_utc"},
    "date": {"date"},
    "time": {"time"},
    "open": {"open", "o"},
    "high": {"high", "h"},
    "low": {"low", "l"},
    "close": {"close", "c", "last", "price"},
    "volume": {"volume", "vol"},
    "tick_volume": {"tick_volume", "tickvolume", "tick_vol", "ticks"},
    "value": {"value", "observation", "obs_value", "val"},
    "series_id": {"series_id", "series", "series_key", "symbol_series"},
    "title": {"title", "event", "event_title", "name", "release"},
    "country": {"country", "nation"},
    "currency": {"currency", "ccy"},
    "importance": {"importance", "impact", "priority"},
    "actual": {"actual"},
    "forecast": {"forecast", "consensus", "expected"},
    "previous": {"previous", "prior"},
}


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hidden_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"}:
            self.hidden_depth += 1
        elif tag.lower() in {"p", "br", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"} and self.hidden_depth:
            self.hidden_depth -= 1
        elif tag.lower() in {"p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.append(data)

    def text(self) -> str:
        joined = " ".join(self.parts)
        lines = [re.sub(r"\s+", " ", line).strip() for line in joined.splitlines()]
        return "\n".join(line for line in lines if line)[:MAX_EXTRACTED_CHARS]


def safe_filename(value: str, fallback: str = "material") -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(value or fallback).name).strip("._")
    return (stem or fallback)[:120]


def safe_series_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", value.upper()).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    return (cleaned or "USER_SERIES")[:64]


def safe_symbol(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9./_-]+", "", value.upper()).strip()
    if not cleaned or len(cleaned) > 24:
        raise ValueError("symbol must be 1-24 characters using letters, numbers, dot, slash, underscore, or hyphen")
    return cleaned


def normalized_columns(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result.columns = [re.sub(r"[^a-z0-9]+", "_", str(column).strip().lower()).strip("_") for column in result.columns]
    return result


def find_column(frame: pd.DataFrame, canonical: str) -> str | None:
    aliases = COLUMN_ALIASES[canonical]
    for column in frame.columns:
        if column in aliases:
            return column
    return None


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_pdf_text(data: bytes) -> tuple[str, list[str]]:
    notes = []
    try:
        from pypdf import PdfReader
    except Exception:
        return "", ["PDF text extraction requires the optional pypdf package; the file was stored as reference material."]
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages[:25]:
            pages.append(page.extract_text() or "")
            if sum(len(part) for part in pages) >= MAX_EXTRACTED_CHARS:
                break
        if len(reader.pages) > 25:
            notes.append("Only the first 25 PDF pages were text-indexed.")
        return "\n".join(pages)[:MAX_EXTRACTED_CHARS], notes
    except Exception as exc:
        return "", [f"PDF text extraction failed: {str(exc)[:160]}"]


def extract_image_metadata(data: bytes) -> tuple[str, list[str]]:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            return (
                f"Image material: format={image.format or 'unknown'}, size={image.width}x{image.height}, mode={image.mode}. "
                "No OCR text was extracted; use chart images as visual reference context unless you also paste their underlying data.",
                [],
            )
    except Exception:
        return "Image material stored. Image metadata could not be read, and no OCR text was extracted.", []


def extract_text_content(data: bytes, *, filename: str = "", mime_type: str = "") -> tuple[str, str, list[str]]:
    extension = Path(filename.lower()).suffix
    lower_mime = (mime_type or "").lower()
    notes: list[str] = []
    if extension == ".pdf" or lower_mime == "application/pdf":
        text, pdf_notes = extract_pdf_text(data)
        return text, "pdf", pdf_notes
    if extension in IMAGE_EXTENSIONS or lower_mime.startswith("image/"):
        text, image_notes = extract_image_metadata(data)
        return text, "image", image_notes
    text = decode_text(data)
    stripped = text.lstrip()
    if extension in {".html", ".htm"} or "text/html" in lower_mime or stripped[:256].lower().startswith(("<!doctype html", "<html")):
        parser = TextExtractor()
        parser.feed(text)
        return parser.text(), "html", notes
    if extension == ".json" or "json" in lower_mime or stripped.startswith(("[", "{")):
        return text[:MAX_EXTRACTED_CHARS], "json", notes
    if extension == ".csv" or "csv" in lower_mime:
        return text[:MAX_EXTRACTED_CHARS], "csv", notes
    if extension == ".tsv":
        return text[:MAX_EXTRACTED_CHARS], "tsv", notes
    return text[:MAX_EXTRACTED_CHARS], "text", notes


def frame_from_json_text(text: str) -> pd.DataFrame | None:
    try:
        payload = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None

    def first_records(value: Any) -> list[dict] | None:
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            return value
        if isinstance(value, dict):
            for key in ("data", "records", "rows", "bars", "events", "observations", "result", "results"):
                found = first_records(value.get(key))
                if found:
                    return found
            for item in value.values():
                found = first_records(item)
                if found:
                    return found
        return None

    try:
        records = first_records(payload)
        if not records:
            return None
        return normalized_columns(pd.DataFrame(records))
    except (ValueError, TypeError, RecursionError, MemoryError):
        return None


def frame_from_delimited_text(text: str) -> pd.DataFrame | None:
    sample = text[:8192]
    if not sample.strip():
        return None
    try:
        frame = pd.read_csv(io.StringIO(text), sep=None, engine="python", nrows=MAX_STRUCTURED_ROWS + 1)
    except Exception:
        return None
    if len(frame.columns) < 2 or len(frame) < 1:
        return None
    return normalized_columns(frame)


def structured_frame(text: str, detected_format: str) -> pd.DataFrame | None:
    if detected_format == "json":
        return frame_from_json_text(text)
    if detected_format in {"csv", "tsv", "text"}:
        return frame_from_delimited_text(text)
    return frame_from_json_text(text) or frame_from_delimited_text(text)


def timestamp_series(frame: pd.DataFrame) -> pd.Series:
    timestamp_column = find_column(frame, "timestamp")
    date_column = find_column(frame, "date")
    time_column = find_column(frame, "time")
    if date_column and time_column:
        values = frame[date_column].astype(str).str.strip() + " " + frame[time_column].astype(str).str.strip()
    elif timestamp_column:
        values = frame[timestamp_column]
    elif date_column:
        values = frame[date_column]
    else:
        return pd.Series([pd.NaT] * len(frame), index=frame.index, dtype="datetime64[ns, UTC]")
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().mean() > 0.9 and numeric.dropna().between(1_000_000_000, 10_000_000_000_000).all():
        unit = "ms" if numeric.dropna().median() > 100_000_000_000 else "s"
        return pd.to_datetime(numeric, unit=unit, utc=True, errors="coerce")
    return pd.to_datetime(values, utc=True, errors="coerce")


def numeric_series(frame: pd.DataFrame, canonical: str, default: float | None = None) -> pd.Series:
    column = find_column(frame, canonical)
    if column is None:
        return pd.Series([default] * len(frame), index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def text_series(frame: pd.DataFrame, canonical: str, default: str = "") -> pd.Series:
    column = find_column(frame, canonical)
    if column is None:
        return pd.Series([default] * len(frame), index=frame.index, dtype="object")
    return frame[column].fillna(default).astype(str).str.strip()


def detect_frame_role(frame: pd.DataFrame) -> str:
    stamps = timestamp_series(frame)
    has_time = stamps.notna().any()
    has_ohlc = all(find_column(frame, key) for key in ("open", "high", "low", "close"))
    if has_time and has_ohlc:
        return "market-bars"
    if has_time and find_column(frame, "title") and any(find_column(frame, key) for key in ("importance", "country", "currency")):
        return "economic-events"
    if has_time and find_column(frame, "value"):
        return "macro-series"
    return "reference"


def row_limit_check(frame: pd.DataFrame) -> None:
    if len(frame) > MAX_STRUCTURED_ROWS:
        raise ValueError(f"structured material has {len(frame)} rows; the safety limit is {MAX_STRUCTURED_ROWS}")


def import_market_frame(frame: pd.DataFrame, *, symbol: str, timeframe: str) -> dict:
    row_limit_check(frame)
    stamps = timestamp_series(frame)
    open_values = numeric_series(frame, "open")
    high = numeric_series(frame, "high")
    low = numeric_series(frame, "low")
    close = numeric_series(frame, "close")
    volume = numeric_series(frame, "volume", 0.0).fillna(0.0)
    tick_volume = numeric_series(frame, "tick_volume", 0.0).fillna(0.0)
    valid = (
        stamps.notna()
        & open_values.notna()
        & high.notna()
        & low.notna()
        & close.notna()
        & (high >= low)
        & (high >= open_values)
        & (high >= close)
        & (low <= open_values)
        & (low <= close)
        & (open_values > 0)
        & (high > 0)
        & (low > 0)
        & (close > 0)
    )
    records = []
    for index in frame.index[valid]:
        records.append({
            "source": "user",
            "symbol": symbol,
            "source_symbol": symbol,
            "timeframe": timeframe,
            "timestamp": utc_iso(stamps.loc[index]),
            "open": float(open_values.loc[index]),
            "high": float(high.loc[index]),
            "low": float(low.loc[index]),
            "close": float(close.loc[index]),
            "volume": float(volume.loc[index] or 0.0),
            "tick_volume": float(tick_volume.loc[index] or 0.0),
        })
    inserted = upsert_market_bars(records)
    return {
        "training_use": "market-bars",
        "rows_received": int(len(frame)),
        "rows_valid": int(valid.sum()),
        "rows_inserted": int(inserted),
        "rows_duplicate_or_unchanged": int(len(records) - inserted),
        "rows_rejected": int(len(frame) - valid.sum()),
        "symbol": symbol,
        "timeframe": timeframe,
        "next_step": "Select user as Training Source and run a new training job; existing finished models do not change retroactively.",
    }


def import_macro_frame(frame: pd.DataFrame, *, fallback_series_id: str, material_title: str) -> dict:
    row_limit_check(frame)
    stamps = timestamp_series(frame)
    values = numeric_series(frame, "value")
    series_values = text_series(frame, "series_id", "")
    valid = stamps.notna() & values.notna()
    inserted = 0
    series_reports = []
    working = frame.loc[valid].copy()
    working["material_stamp"] = stamps.loc[valid]
    working["material_value"] = values.loc[valid]
    working["material_series"] = series_values.loc[valid] if len(series_values) == len(frame) else ""
    grouped = working.groupby(working["material_series"].map(lambda value: safe_series_id(value) if value else safe_series_id(fallback_series_id)), sort=True)
    for series_id, group in grouped:
        records = []
        for item in group.itertuples(index=False):
            records.append({
                "source": "user",
                "series_id": series_id,
                "timestamp": utc_iso(item.material_stamp),
                "value": float(item.material_value),
                "metadata": {"material": material_title, "origin": "user-supplied knowledge material"},
            })
        count = upsert_macro_values(records)
        inserted += count
        series_reports.append({"series_id": series_id, "rows_valid": len(records), "rows_inserted": count})
    return {
        "training_use": "macro-series",
        "rows_received": int(len(frame)),
        "rows_valid": int(valid.sum()),
        "rows_inserted": int(inserted),
        "rows_rejected": int(len(frame) - valid.sum()),
        "series": series_reports,
        "availability_note": "User macro observations are lagged conservatively by the training pipeline unless a more specific built-in publication rule exists.",
        "next_step": "Run a new training job with macro features enabled; existing finished models do not change retroactively.",
    }


def import_calendar_frame(frame: pd.DataFrame, *, material_title: str) -> dict:
    row_limit_check(frame)
    stamps = timestamp_series(frame)
    titles = text_series(frame, "title")
    valid = stamps.notna() & titles.ne("")
    countries = text_series(frame, "country")
    currencies = text_series(frame, "currency")
    importance = text_series(frame, "importance")
    actual = numeric_series(frame, "actual")
    forecast = numeric_series(frame, "forecast")
    previous = numeric_series(frame, "previous")
    records = []
    for index in frame.index[valid]:
        stamp_text = utc_iso(stamps.loc[index])
        title = titles.loc[index][:240]
        event_key = f"{stamp_text}|{title}|{countries.loc[index]}|{currencies.loc[index]}"
        event_id = hashlib.sha256(event_key.encode("utf-8")).hexdigest()[:32]
        records.append({
            "source": "user",
            "event_id": event_id,
            "timestamp": stamp_text,
            "title": title,
            "country": countries.loc[index][:32],
            "currency": currencies.loc[index][:12].upper(),
            "importance": importance.loc[index][:32].lower(),
            "actual": None if pd.isna(actual.loc[index]) else float(actual.loc[index]),
            "forecast": None if pd.isna(forecast.loc[index]) else float(forecast.loc[index]),
            "previous": None if pd.isna(previous.loc[index]) else float(previous.loc[index]),
            "raw": {"material": material_title, "origin": "user-supplied knowledge material"},
        })
    inserted = upsert_economic_events(records)
    return {
        "training_use": "economic-events",
        "rows_received": int(len(frame)),
        "rows_valid": int(valid.sum()),
        "rows_inserted_or_updated": int(inserted),
        "rows_rejected": int(len(frame) - valid.sum()),
        "next_step": "Run a new training job with calendar features enabled; existing finished models do not change retroactively.",
    }


def import_structured_frame(
    frame: pd.DataFrame,
    *,
    role: str,
    symbol: str,
    timeframe: str,
    series_id: str,
    material_title: str,
) -> dict:
    resolved_role = detect_frame_role(frame) if role == "auto" else role
    if resolved_role == "market-bars":
        return import_market_frame(frame, symbol=symbol, timeframe=timeframe)
    if resolved_role == "macro-series":
        return import_macro_frame(frame, fallback_series_id=series_id or material_title, material_title=material_title)
    if resolved_role == "economic-events":
        return import_calendar_frame(frame, material_title=material_title)
    return {
        "training_use": "reference",
        "rows_received": int(len(frame)),
        "rows_inserted": 0,
        "note": "No supported timestamped market, macro, or calendar structure was detected. The material remains searchable reference context.",
    }


def validate_public_https_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("link must be a valid http:// or https:// URL")
    if parsed.username or parsed.password:
        raise ValueError("links with embedded usernames or passwords are not accepted")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"link host could not be resolved: {parsed.hostname}") from exc
    validated_public_address = False
    for family, _, _, _, sockaddr in addresses:
        try:
            address = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if address.is_private or address.is_loopback or address.is_link_local or address.is_multicast or address.is_reserved or address.is_unspecified:
            raise ValueError("private, loopback, and local-network links are not accepted; paste local data directly instead")
        validated_public_address = True
    if not validated_public_address:
        raise ValueError(f"link host address could not be validated: {parsed.hostname}")
    return parsed.geturl()


def fetch_link_bytes(url: str) -> tuple[bytes, str, str]:
    current_url = validate_public_https_url(url)
    try:
        for _redirect_number in range(6):
            with requests.get(
                current_url,
                timeout=REQUEST_TIMEOUT,
                stream=True,
                allow_redirects=False,
                headers={"User-Agent": USER_AGENT, "Accept": "text/csv,application/json,text/plain,text/html,application/pdf,image/*;q=0.8,*/*;q=0.5"},
            ) as response:
                if 300 <= response.status_code < 400:
                    location = response.headers.get("location") or ""
                    if not location:
                        raise ValueError(f"link redirected without a location header (HTTP {response.status_code})")
                    current_url = validate_public_https_url(urljoin(current_url, location))
                    continue
                if response.status_code >= 400:
                    raise ValueError(f"link returned HTTP {response.status_code}")
                chunks = []
                size = 0
                for chunk in response.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > MAX_LINK_BYTES:
                        raise ValueError(f"link content exceeds the {MAX_LINK_BYTES // (1024 * 1024)} MB safety limit")
                    chunks.append(chunk)
                content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                filename = Path(urlparse(current_url).path).name or "linked-material"
                suffixes = {
                    "text/csv": ".csv",
                    "application/json": ".json",
                    "text/plain": ".txt",
                    "text/html": ".html",
                    "application/pdf": ".pdf",
                    "image/png": ".png",
                    "image/jpeg": ".jpg",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                }
                if not Path(filename).suffix:
                    filename = f"{filename}{suffixes.get(content_type, '.html')}"
                return b"".join(chunks), content_type, filename
        raise ValueError("link redirects too many times")
    except requests.RequestException as exc:
        raise ValueError(f"link could not be fetched: {str(exc)[:180]}") from exc


def insert_knowledge_item(
    *,
    kind: str,
    title: str,
    source_uri: str = "",
    filename: str = "",
    mime_type: str = "",
    data: bytes = b"",
    data_role: str = "auto",
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    series_id: str = "",
) -> dict:
    if data_role not in DATA_ROLES:
        raise ValueError(f"data_role must be one of {', '.join(sorted(DATA_ROLES))}")
    if not data:
        raise ValueError("material content is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"material exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB safety limit")
    symbol = safe_symbol(symbol)
    timeframe = timeframe.upper().strip()
    if not re.fullmatch(r"[A-Z0-9]{2,4}", timeframe):
        raise ValueError("timeframe must use the project's timeframe code format, such as M15 or H1")

    clean_title = re.sub(r"\s+", " ", (title or "").strip())[:180]
    clean_filename = safe_filename(filename, "pasted-material.txt")
    if not clean_title:
        clean_title = Path(clean_filename).stem.replace("_", " ")[:180] or "Untitled material"
    sha256 = hashlib.sha256(data).hexdigest()
    extracted, detected_format, notes = extract_text_content(data, filename=clean_filename, mime_type=mime_type)

    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    storage_path = ""
    binary_kinds = {"file", "image", "link"}
    if kind in binary_kinds or detected_format in {"pdf", "image"}:
        stored_name = f"{uuid.uuid4().hex[:12]}-{clean_filename}"
        target = KNOWLEDGE_DIR / stored_name
        target.write_bytes(data)
        storage_path = str(target)

    report: dict[str, Any] = {"notes": notes}
    status = "stored"
    training_use = "reference"
    structured_text = decode_text(data) if detected_format in {"csv", "tsv", "json", "text"} else extracted
    frame = structured_frame(structured_text, detected_format) if structured_text else None
    if frame is not None and data_role != "reference":
        try:
            report.update(import_structured_frame(
                frame,
                role=data_role,
                symbol=symbol,
                timeframe=timeframe,
                series_id=safe_series_id(series_id or clean_title),
                material_title=clean_title,
            ))
            training_use = report.get("training_use", "reference")
            if training_use == "reference":
                status = "stored"
            elif report.get("rows_rejected"):
                status = "ingested-with-warnings"
            else:
                status = "ingested"
        except Exception as exc:
            status = "stored-with-warnings"
            report.update({"training_use": "reference", "error": str(exc)[:500]})
    elif data_role != "reference":
        report["note"] = "Stored as reference context because no supported structured table was detected. Use CSV/JSON rows with timestamp plus OHLC, value, or event columns for direct model-training ingestion."

    item_id = execute(
        """
        INSERT INTO knowledge_items(
            kind,title,source_uri,filename,mime_type,sha256,byte_size,data_role,training_use,
            detected_format,status,storage_path,extracted_text,ingest_report
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            kind, clean_title, source_uri[:1000], clean_filename, (mime_type or "")[:120], sha256, len(data), data_role,
            training_use, detected_format, status, storage_path, extracted[:MAX_EXTRACTED_CHARS],
            json.dumps(report, separators=(",", ":")),
        ),
    )
    return get_knowledge_item(item_id) or {"id": item_id, "status": status, "ingest_report": report}


def public_knowledge_item(item: dict, *, include_text: bool = False) -> dict:
    result = dict(item)
    try:
        result["ingest_report"] = json.loads(result.get("ingest_report") or "{}")
    except ValueError:
        result["ingest_report"] = {}
    text = result.pop("extracted_text", "") or ""
    result["excerpt"] = re.sub(r"\s+", " ", text).strip()[:420]
    result.pop("storage_path", None)
    if include_text:
        result["extracted_text"] = text
    return result


def list_knowledge_items(limit: int = 50) -> list[dict]:
    limit = max(1, min(200, int(limit)))
    return [
        public_knowledge_item(item)
        for item in rows("SELECT * FROM knowledge_items ORDER BY id DESC LIMIT ?", (limit,))
    ]


def get_knowledge_item(item_id: int) -> dict | None:
    found = rows("SELECT * FROM knowledge_items WHERE id=? LIMIT 1", (int(item_id),))
    return public_knowledge_item(found[0], include_text=True) if found else None


def knowledge_summary() -> dict:
    counts = rows("SELECT training_use,status,COUNT(*) AS items,SUM(byte_size) AS bytes FROM knowledge_items GROUP BY training_use,status")
    market = rows("SELECT COUNT(*) AS rows,COUNT(DISTINCT symbol || ':' || timeframe) AS series FROM market_bars WHERE source='user'")
    macro = rows("SELECT COUNT(*) AS rows,COUNT(DISTINCT series_id) AS series FROM macro_series WHERE source='user'")
    calendar = rows("SELECT COUNT(*) AS rows FROM economic_events WHERE source='user'")
    return {
        "items": counts,
        "training_rows": {
            "market_bars": market[0] if market else {"rows": 0, "series": 0},
            "macro_series": macro[0] if macro else {"rows": 0, "series": 0},
            "economic_events": calendar[0] if calendar else {"rows": 0},
        },
        "boundary": "Only timestamped structured rows become model features. Documents, notes, links, and images are retained as auditable reference context and never create trading signals by themselves.",
    }


def ingest_text_material(*, title: str, content: str, data_role: str, symbol: str, timeframe: str, series_id: str = "") -> dict:
    return insert_knowledge_item(
        kind="text",
        title=title,
        filename=f"{safe_filename(title, 'pasted-material')}.txt",
        mime_type="text/plain",
        data=(content or "").encode("utf-8"),
        data_role=data_role,
        symbol=symbol,
        timeframe=timeframe,
        series_id=series_id,
    )


def ingest_file_material(*, title: str, filename: str, mime_type: str, content_base64: str, data_role: str, symbol: str, timeframe: str, series_id: str = "") -> dict:
    if len(content_base64 or "") > (MAX_UPLOAD_BYTES * 4 // 3) + 16:
        raise ValueError(f"file content exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB safety limit")
    try:
        data = base64.b64decode(content_base64 or "", validate=True)
    except ValueError as exc:
        raise ValueError("file content is not valid base64") from exc
    return insert_knowledge_item(
        kind="image" if (mime_type or "").lower().startswith("image/") else "file",
        title=title or Path(filename or "").stem,
        filename=filename,
        mime_type=mime_type,
        data=data,
        data_role=data_role,
        symbol=symbol,
        timeframe=timeframe,
        series_id=series_id,
    )


def ingest_link_material(*, title: str, url: str, data_role: str, symbol: str, timeframe: str, series_id: str = "") -> dict:
    data, mime_type, filename = fetch_link_bytes(url)
    return insert_knowledge_item(
        kind="link",
        title=title or Path(filename).stem or url,
        source_uri=validate_public_https_url(url),
        filename=filename,
        mime_type=mime_type,
        data=data,
        data_role=data_role,
        symbol=symbol,
        timeframe=timeframe,
        series_id=series_id,
    )
