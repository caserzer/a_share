"""Download public, revision-pinned author files into a separate local cache."""
import concurrent.futures
import hashlib
from pathlib import Path
import sys
import requests

REV = "82c2aa5fcdda6b4ff00caeba68b0903f13d0e1a5"
MODEL = "FinStep/Alpha-R1"
def verified(path, item):
    if not path.is_file() or path.stat().st_size != item["size"]:
        return False
    if item.get("lfs"):
        with path.open("rb") as reader:
            return hashlib.file_digest(reader, "sha256").hexdigest() == item["lfs"]["sha256"]
    blob = path.read_bytes()
    git_header = b"blob " + str(len(blob)).encode("ascii") + b"\0"
    return hashlib.sha1(git_header + blob).hexdigest() == item["blobId"]


def fetch(root):
    root.mkdir(parents=True, exist_ok=True)
    response = requests.get(f"https://huggingface.co/api/models/{MODEL}/revision/{REV}?blobs=true", timeout=60)
    response.raise_for_status()
    files = [x for x in response.json()["siblings"] if x["rfilename"].endswith((".txt", ".json", ".safetensors", ".jinja"))]
    def get_file(item):
        name = item["rfilename"]
        path = root / name
        tmp = path.with_suffix(path.suffix + ".partial")
        if verified(path, item):
            return
        sha = hashlib.sha256()
        # Separate direct downloads from tiny range-probe CDN cache entries.
        url = f"https://huggingface.co/{MODEL}/resolve/{REV}/{name}?download=true"
        with requests.get(url, stream=True, timeout=(30, 120)) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for buf in r.iter_content(chunk_size=2**20):
                    f.write(buf)
                    sha.update(buf)
        if tmp.stat().st_size != item["size"] or (sha.hexdigest() != item["lfs"]["sha256"] if item.get("lfs") else not verified(tmp, item)):
            raise IOError(f"content verification failed for {name}, bytes {tmp.stat().st_size}")
        tmp.replace(path)
        print(name, path.stat().st_size, flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(get_file, files))
    print("Verified model revision", REV, flush=True)

if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
