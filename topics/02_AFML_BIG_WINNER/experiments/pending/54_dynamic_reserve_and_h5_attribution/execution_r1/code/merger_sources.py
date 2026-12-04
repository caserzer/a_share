"""Archive dated issuer notices and verify conversion ratios, delisting and first listing against their text."""
import re
import pymupdf
from extension_collect import *
def main():
    base=RUN/"extension/merger_sources";base.mkdir(exist_ok=True)
    notices=[
        ("xinda","2026-10-13/1225601913.PDF",("0.5210","10月19日")),
        ("dongxing","2026-10-13/1225602055.PDF",("0.4376","10月19日")),
        ("listing","2026-10-27/1225627349.PDF",("10月29日","0.5210","0.4376"))]
    log=[]
    for name,suffix,required in notices:
        url="https://static.cninfo.com.cn/finalpage/"+suffix;p=base/(name+".pdf")
        if not p.is_file():
            response=requests.get(url,timeout=(6,20));response.raise_for_status()
            assert response.content.startswith(b"%PDF");p.write_bytes(response.content)
        with pymupdf.open(p) as document:
            rawtext="\n".join(page.get_text() for page in document)
        text=re.sub(r"\s+","",rawtext)
        assert all(s in text for s in required),(name,required)
        log.append(dict(source=url,published=suffix[:10],sha256=digest(p),evidence=list(required),retrieved=datetime.now(timezone.utc).isoformat()))
    jsonout(base/"notices.json",log);print("three issuer notices verified")
if __name__=="__main__":main()
