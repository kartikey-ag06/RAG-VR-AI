"""Parse and validate the organisation member import format."""
import csv
import io
import re

from core.sdk.context import PolicyDenied

MAX_CSV_BYTES = 256 * 1024
MAX_ROWS = 500
DEFAULT_TTL_HOURS = 24
MAX_TTL_HOURS = 720
REQUIRED_COLUMNS = {"name", "role", "products"}
OPTIONAL_COLUMNS = {"groups", "ttl_hours"}


def checked_rows(source, enabled_products):
    if len(source.encode("utf-8")) > MAX_CSV_BYTES:
        raise PolicyDenied("CSV exceeds 256 KiB", 413)
    reader = csv.reader(io.StringIO(source.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        headers = [field.strip().lower() for field in next(reader, [])]
        if (len(headers) != len(set(headers)) or not REQUIRED_COLUMNS <= set(headers)
                or set(headers) - REQUIRED_COLUMNS - OPTIONAL_COLUMNS):
            raise PolicyDenied("Expected name, role, products, and optional groups and ttl_hours columns", 422)
        rows = []
        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not any(field.strip() for field in fields):
                continue
            if len(rows) >= MAX_ROWS:
                raise PolicyDenied("CSV exceeds 500 member rows", 422)
            if len(fields) != len(headers):
                rows.append({"row": line, "errors": ["Wrong number of columns"]})
                continue
            data = dict(zip(headers, (field.strip() for field in fields)))
            name, role = data["name"], data["role"].lower()
            products = split_items(data["products"])
            groups = split_items(data.get("groups", ""))
            ttl = data.get("ttl_hours", "") or str(DEFAULT_TTL_HOURS)
            errors = []
            if not name or len(name) > 60 or any(ord(char) < 32 for char in name):
                errors.append("Name must contain 1–60 printable characters")
            if role not in {"member", "user"}:
                errors.append("Bulk import supports ordinary members only")
            if not products or any(product not in enabled_products for product in products):
                errors.append("List enabled product IDs separated by semicolons")
            if len(groups) > 20 or any(not re.fullmatch(r"[\w .@-]{1,40}", group) for group in groups):
                errors.append("Use up to 20 group names separated by semicolons")
            if not re.fullmatch(r"[0-9]{1,3}", ttl) or not 1 <= int(ttl) <= MAX_TTL_HOURS:
                errors.append("Credential lifetime must be 1–720 hours")
            rows.append({"row": line, "name": name[:60], "products": products, "groups": groups,
                         "ttl_hours": int(ttl) if not errors else None, "errors": errors})
    except csv.Error:
        raise PolicyDenied(f"Malformed CSV near line {reader.line_num}", 422) from None
    if not rows:
        raise PolicyDenied("CSV has no member rows", 422)
    return rows


def split_items(value):
    return list(dict.fromkeys(item.strip() for item in value.split(";") if item.strip()))


def credential_download(records):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("row", "name", "member_id", "credential", "expires_at_utc", "status"))
    for row, name, member_id, credential, expires, status in records:
        # User-provided names must stay inert when an administrator opens the CSV in a spreadsheet.
        if name.startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
            name = "'" + name
        writer.writerow((row, name, member_id, credential, expires, status))
    return output.getvalue()
