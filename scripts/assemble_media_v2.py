"""Assemble approved-for-public-storage chunks. Never call Instagram or create a publication manifest."""
import hashlib, json, os, re, sys
from pathlib import Path
ROOT = Path.cwd().resolve()
MAX_PART = 786432
MAX_ASSET = 95 * 1024 * 1024
DIAGNOSTIC = os.environ.get("GITHUB_REF_NAME") == "diagnostics/media-transfer-20261215"

def require(condition, message):
    if not condition:
        raise ValueError(message)

def checked(relative):
    p = ROOT / relative
    require(p.resolve().is_relative_to(ROOT) and p.resolve() == p, "Unsafe path")
    return p

def hash_file(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def assemble(request):
    match = re.fullmatch(r"ingest-v2/([A-Za-z0-9_-]{1,80})/request\.json", request)
    require(match is not None, "Invalid request path")
    job = match.group(1)
    req = checked(request)
    data = json.loads(req.read_text())
    require(data.get("version") == 1 and data.get("status") == "approved_for_storage" and data.get("job_id") == job, "Explicit storage approval required")
    assets = data["assets"]
    require(isinstance(assets, list) and 1 <= len(assets) <= 20, "Invalid asset count")
    out_dir = checked(f"staged-media/{job}")
    out_dir.mkdir(parents=True, exist_ok=True)
    results, used, names = [], set(), set()
    for item in assets:
        name, size, digest = item["filename"], item["size_bytes"], item["sha256"]
        allowed = r"[A-Za-z0-9_-]{1,80}\.(mp4|mov|jpg|jpeg|png|webp|bin)" if DIAGNOSTIC else r"[A-Za-z0-9_-]{1,80}\.(mp4|mov|jpg|jpeg|png|webp)"
        require(re.fullmatch(allowed, name) and name not in names, "Invalid or duplicate asset name")
        names.add(name)
        require(type(size) is int and 0 < size <= MAX_ASSET and re.fullmatch(r"[0-9a-f]{64}", digest), "Invalid asset length/hash")
        parts = item["parts"]
        require(isinstance(parts, list) and 1 <= len(parts) <= 1024, "Invalid part count")
        for part in parts:
            require(re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.part", part) and part not in used, "Invalid or reused part")
            used.add(part)
        target = checked(f"staged-media/{job}/{name}")
        if target.exists():
            require(target.stat().st_size == size and hash_file(target) == digest, "Existing staged file differs")
        else:
            tmp = checked(f"staged-media/{job}/{name}.tmp")
            total = 0
            h = hashlib.sha256()
            try:
                with tmp.open("wb") as out:
                    for part in parts:
                        p = checked(f"ingest-v2/{job}/{part}")
                        require(p.is_file() and 0 < p.stat().st_size <= MAX_PART, "Missing/oversized part")
                        b = p.read_bytes()
                        total += len(b)
                        require(total <= size, "Asset too large")
                        h.update(b)
                        out.write(b)
                require(total == size and h.hexdigest() == digest, "Full asset SHA-256/size mismatch")
                tmp.replace(target)
            finally:
                if tmp.exists():
                    tmp.unlink()
        results.append({"path": target.relative_to(ROOT).as_posix(), "size_bytes": size, "sha256": digest, "parts": len(parts)})
        print("VERIFIED_STORED_ASSET", name, size, digest, flush=True)
    receipt = checked(f"ingest-v2/{job}/receipt.json")
    receipt.write_text(json.dumps({"status": "verified_storage_only", "job_id": job, "assets": results, "source_commit": os.environ.get("GITHUB_SHA", "local-test")}, indent=2) + "\n")
    for part in used:
        p = checked(f"ingest-v2/{job}/{part}")
        if p.exists():
            p.unlink()

if __name__ == "__main__":
    for arg in sys.argv[1:]:
        assemble(arg)
