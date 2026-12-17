"""Phone photos that always work.

iPhones save photos as HEIC, which most browsers, Kintone and Claude can't
open, and a phone photo is often 3-12 MB. Two layers fix that:

1. On the page (CLIENT_JS, added to every page with a file box): each photo
   is turned into a small JPEG before it is sent, so uploads are fast on a
   phone signal. Recon photos only need to show the car (Marc, Dec 16): about
   640 x 480, roughly 40-80 KB each. Paper (estimates, invoices, insurance
   certificates) stays readable at 1600 px, since Jimmy reads the numbers. Arbitration
   evidence photos go to the auction, so they stay sharp at 2048 px. If the browser can't open the photo
   (HEIC on Android or Windows), it is sent as is.
2. On the server (fix / read_upload): anything that still arrives as HEIC is
   turned into a JPEG and shrunk the same way. Phone
   rotation (EXIF) is applied so photos stand up the right way.

PDFs and anything that isn't a photo pass through untouched. If a photo can't
be read at all it is kept as it came, so nothing is ever lost.
"""
from __future__ import annotations

import io
import re
from typing import Any

PHOTO_SIDE = 640         # long side of a recon photo, in pixels (640 x 480)
PHOTO_QUALITY = 70
DOC_SIDE = 1600          # long side of a photo of paper: estimate, invoice, insurance certificate
DOC_QUALITY = 80
EVIDENCE_SIDE = 2048     # arbitration evidence (Dec 17): goes to Manheim, so damage must be easy to see
EVIDENCE_QUALITY = 85
EVIDENCE_FIELDS = {"arb_photos"}
DOC_FIELDS = {"estimate_file", "invoice_file", "file", "coi", "receipt"}  # upload boxes that take paper, not car photos
# receipt_0, receipt_1 ...: one receipt box per row on the Costs page (costs.py)
MAX_RAW_UPLOAD = 40 * 1024 * 1024  # what the server will take before shrinking (a big HEIC or PNG)

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif"}
_HEIF_EXT = re.compile(r"\.(heic|heif|hif|avif)$", re.I)
_heif_ready: bool | None = None


def _register_heif() -> bool:
    global _heif_ready
    if _heif_ready is None:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
            _heif_ready = True
        except Exception:  # noqa: BLE001 - without it, HEIC is kept as it came
            _heif_ready = False
    return _heif_ready


def sniff(blob: bytes) -> str:
    """The real type from the first bytes (phones and browsers often send the wrong one)."""
    head = blob[:16]
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"%PDF"):
        return "application/pdf"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return "image/webp"
    if blob[4:8] == b"ftyp":
        if blob[8:12] == b"avif":
            return "image/avif"
        if blob[8:12] in _HEIF_BRANDS or any(blob[i:i + 4] in _HEIF_BRANDS for i in range(16, min(len(blob), 40), 4)):
            return "image/heic"
    return ""


def is_heic(blob: bytes, ctype: str = "", filename: str = "") -> bool:
    return (sniff(blob) in ("image/heic", "image/avif")
            or (ctype or "").lower() in ("image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence")
            or bool(_HEIF_EXT.search(filename or "")))


def fix(blob: bytes, ctype: str = "", filename: str = "", doc: bool = True,
        evidence: bool = False) -> tuple[bytes, str]:
    """Return (bytes, content type) ready to store and show anywhere. doc=False for a
    recon photo (640 px); the default keeps paper readable (1600 px); evidence=True for
    arbitration photos that go to the auction (2048 px)."""
    side, quality = (EVIDENCE_SIDE, EVIDENCE_QUALITY) if evidence else \
        (DOC_SIDE, DOC_QUALITY) if doc else (PHOTO_SIDE, PHOTO_QUALITY)
    if not blob:
        return blob, ctype
    real = sniff(blob)
    if real == "application/pdf":
        return blob, "application/pdf"
    heic = is_heic(blob, ctype, filename)
    if not heic and real not in ("image/jpeg", "image/png", "image/webp") and not (ctype or "").startswith("image/"):
        return blob, ctype or real or "application/octet-stream"
    if real == "image/gif":
        return blob, "image/gif"  # may be animated; leave it
    if heic and not _register_heif():
        return blob, "image/heic"
    try:
        from PIL import Image, ImageOps
        im: Any = Image.open(io.BytesIO(blob))
        big = max(im.size) > side or len(blob) > side * side // 4  # 100 KB for a photo, 640 KB for paper
        if not (heic or big or real == "image/webp"):
            return blob, real or ctype  # already a fine JPEG or PNG: keep the original bytes
        if real == "image/png" and _has_alpha(im) and max(im.size) <= side:
            return blob, "image/png"  # a screenshot with see-through parts: leave it
        im = ImageOps.exif_transpose(im)  # stand it up the way the phone held it
        im.thumbnail((side, side), Image.LANCZOS)
        exif = _exif(im)
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=quality, optimize=True, **({"exif": exif} if exif else {}))
        data = out.getvalue()
        if real == "image/jpeg" and len(data) >= len(blob):
            return blob, "image/jpeg"
        return data, "image/jpeg"
    except Exception:  # noqa: BLE001 - a photo that can't be read is kept as it came
        return blob, ("image/heic" if heic else (real or ctype or "application/octet-stream"))


def _exif(im: Any) -> bytes:
    """Keep the photo's date and place (useful proof), minus the rotation already applied."""
    try:
        ex = im.getexif()
        ex.pop(0x0112, None)
        return ex.tobytes() if len(ex) else b""
    except Exception:  # noqa: BLE001
        return b""


def _has_alpha(im: Any) -> bool:
    return im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)


def accepted(blob: bytes, ctype: str, filename: str = "") -> bool:
    """A photo or PDF (HEIC included, even when the phone calls it application/octet-stream)."""
    c = (ctype or "").lower()
    return c.startswith("image/") or c == "application/pdf" or bool(sniff(blob)) or bool(_HEIF_EXT.search(filename or ""))


async def read_upload(v: Any, field: str = "", limit: int = MAX_RAW_UPLOAD) -> tuple[bytes, str] | None:
    """Read one uploaded file from a form box and fix it. None when empty or too big."""
    data = await v.read()
    if not data or len(data) > limit:
        return None
    return fix(data, getattr(v, "content_type", "") or "", getattr(v, "filename", "") or "",
               doc=field in DOC_FIELDS or field.startswith("receipt_"), evidence=field in EVIDENCE_FIELDS)


# Added before </body> on any page that has a file box (see app.py). Plain JS, no libraries.
CLIENT_JS = r"""<script>/* Jimmy: shrink phone photos and turn HEIC into JPEG before upload */
(function(){
var DOCS=/^(estimate_file|invoice_file|file|coi|receipt(_\d+)?)$/,EVID=/^arb_photos$/;
function canShrink(f){return f&&/^image\//i.test(f.type||'')&&!/gif|svg/i.test(f.type)||/\.(heic|heif)$/i.test(f.name||'');}
function load(f){
  if(window.createImageBitmap){
    return createImageBitmap(f,{imageOrientation:'from-image'}).catch(function(){return createImageBitmap(f);}).catch(function(){return viaImg(f);});
  }
  return viaImg(f);
}
function viaImg(f){return new Promise(function(ok,no){var u=URL.createObjectURL(f),i=new Image();
  i.onload=function(){ok(i);};i.onerror=function(){URL.revokeObjectURL(u);no();};i.src=u;});}
function shrink(f,doc){
  var MAX=doc==2?2048:doc?1600:640,Q=doc==2?0.85:doc?0.8:0.7,BIG=doc==2?1048576:doc?655360:102400;
  if(!canShrink(f))return Promise.resolve(f);
  return load(f).then(function(b){
    var w=b.width||b.naturalWidth,h=b.height||b.naturalHeight,s=Math.min(1,MAX/Math.max(w,h));
    var heic=/heic|heif/i.test(f.type)||/\.(heic|heif)$/i.test(f.name||'');
    if(s===1&&!heic&&/jpe?g/i.test(f.type)&&f.size<BIG)return f;
    var c=document.createElement('canvas');c.width=Math.round(w*s);c.height=Math.round(h*s);
    c.getContext('2d').drawImage(b,0,0,c.width,c.height);
    return new Promise(function(ok){c.toBlob(function(bl){
      if(!bl||(!heic&&bl.size>=f.size)){ok(f);return;}
      ok(new File([bl],(f.name||'photo').replace(/\.[^.]*$/,'')+'.jpg',{type:'image/jpeg'}));},'image/jpeg',Q);});
  }).catch(function(){return f;});
}
function busy(form,on){if(!form)return;form.querySelectorAll('button,input[type=submit]').forEach(function(b){
  if(on){b.dataset.jwas=b.disabled?'1':'';b.disabled=true;}else{b.disabled=b.dataset.jwas==='1';}});}
document.addEventListener('change',function(e){
  var inp=e.target;if(!inp||inp.type!=='file'||!inp.files||!inp.files.length||inp.dataset.jfixed)return;
  if(!window.DataTransfer||!window.File)return;
  var files=Array.prototype.slice.call(inp.files);if(!files.some(canShrink))return;
  var note=inp.nextElementSibling&&inp.nextElementSibling.className==='jphoto'?inp.nextElementSibling:null;
  if(!note){note=document.createElement('small');note.className='jphoto';note.style.cssText='display:block;color:#555;margin:2px 0';inp.insertAdjacentElement('afterend',note);}
  note.textContent='Getting '+(files.length>1?files.length+' photos':'the photo')+' ready...';
  busy(inp.form,true);
  var doc=EVID.test(inp.name||'')?2:DOCS.test(inp.name||'');
  Promise.all(files.map(function(f){return shrink(f,doc);})).then(function(out){
    try{var dt=new DataTransfer();out.forEach(function(f){dt.items.add(f);});inp.dataset.jfixed='1';inp.files=dt.files;}catch(x){}
    var mb=out.reduce(function(a,f){return a+f.size;},0)/1048576;
    var kb=Math.round(mb*1024);
    note.textContent=(out.length>1?out.length+' photos':'Photo')+' ready ('+(kb<1024?kb+' KB':mb.toFixed(1)+' MB')+').';
  }).finally(function(){busy(inp.form,false);setTimeout(function(){delete inp.dataset.jfixed;},0);});
},true);
})();</script>"""


def add_client_js(html: str) -> str:
    """Put CLIENT_JS on a page that has a file box (once)."""
    if "type=file" not in html and 'type="file"' not in html and "type='file'" not in html:
        return html
    if "Jimmy: shrink phone photos" in html:
        return html
    i = html.lower().rfind("</body>")
    return html[:i] + CLIENT_JS + html[i:] if i >= 0 else html + CLIENT_JS
