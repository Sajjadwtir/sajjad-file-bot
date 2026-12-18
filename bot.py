#!/usr/bin/env python3
"""ربات تلگرام تبدیل فایل به لینک و لینک به فایل — نسخه کامل (Render/Webhook). فقط stdlib."""
from __future__ import annotations
import base64, hashlib, hmac, html, ipaddress, json, mimetypes, os, re, secrets, shutil, socket, sys, threading, time
import urllib.error, urllib.parse, urllib.request
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists(): return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line: continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and key not in os.environ: os.environ[key] = value

@dataclass
class Config:
    bot_token: str
    base_url: str = ""
    host: str = "127.0.0.1"
    port: int = 8080
    storage_dir: Path = Path("storage")
    link_ttl_hours: float = 48.0
    max_telegram_file_mb: float = 20.0
    max_download_mb: float = 50.0
    max_files_per_user: int = 50
    max_storage_per_user_mb: float = 500.0
    allowed_user_ids: frozenset = frozenset()
    telegram_api_base: str = "https://api.telegram.org"
    allow_private_urls: bool = False
    ai_api_key: str = ""
    ai_base_url: str = "https://openrouter.ai/api/v1"
    ai_model: str = "openrouter/free"
    webhook: bool = False
    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        allowed = frozenset(int(x) for x in re.split(r"[,\s]+", os.environ.get("ALLOWED_USER_IDS","").strip()) if x.isdigit())
        render_url = os.environ.get("RENDER_EXTERNAL_URL","").strip().rstrip("/")
        return cls(
            bot_token=os.environ.get("BOT_TOKEN","").strip(),
            base_url=os.environ.get("BASE_URL","").strip().rstrip("/") or render_url,
            host=os.environ.get("HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"),
            port=int(os.environ.get("PORT","8080")),
            storage_dir=Path(os.environ.get("STORAGE_DIR","storage")),
            link_ttl_hours=float(os.environ.get("LINK_TTL_HOURS","48")),
            max_telegram_file_mb=float(os.environ.get("MAX_TELEGRAM_FILE_MB","20")),
            max_download_mb=float(os.environ.get("MAX_DOWNLOAD_MB","50")),
            max_files_per_user=int(os.environ.get("MAX_FILES_PER_USER","50")),
            max_storage_per_user_mb=float(os.environ.get("MAX_STORAGE_PER_USER_MB","500")),
            allowed_user_ids=allowed,
            telegram_api_base=os.environ.get("TELEGRAM_API_BASE","https://api.telegram.org").rstrip("/"),
            allow_private_urls=os.environ.get("ALLOW_PRIVATE_URLS","").lower() in {"1","true","yes"},
            ai_api_key=os.environ.get("AI_API_KEY","").strip(),
            ai_base_url=os.environ.get("AI_BASE_URL","https://openrouter.ai/api/v1").strip().rstrip("/"),
            ai_model=os.environ.get("AI_MODEL","openrouter/free").strip(),
            webhook=os.environ.get("WEBHOOK","").lower() in {"1","true","yes"} or bool(render_url),
        )

BTN_FILE_TO_LINK="📤 تبدیل فایل به لینک"; BTN_LINK_TO_FILE="📥 تبدیل لینک به فایل"
BTN_MY_FILES="📁 مدیریت فایل‌ها"; BTN_MY_LINKS="🔗 لینک‌های من"
BTN_STATUS="📊 وضعیت دانلود و آپلود"; BTN_SETTINGS="⚙️ تنظیمات"; BTN_HELP="❓ راهنمای استفاده"
BTN_CHAT="💬 گفتگو با Muse"
TTL_OPTIONS=[(1,"۱ ساعت"),(6,"۶ ساعت"),(24,"۲۴ ساعت"),(48,"۴۸ ساعت"),(168,"۷ روز"),(720,"۳۰ روز")]
PAGE_SIZE=5
HELP_TEXT="""❓ راهنمای استفاده

📤 تبدیل فایل به لینک
دکمه را بزن و فایل بفرست (سند، عکس، فیلم، موسیقی، فایل فشرده و…). لینک مستقیم دانلود می‌گیری؛ روی لینک بزن تا کپی شود یا دکمهٔ «کپی لینک» را بزن.

📥 تبدیل لینک به فایل
دکمه را بزن و لینک مستقیم دانلود را بفرست. لینک اشتراکی Google Drive، Dropbox، OneDrive و GitHub هم پشتیبانی می‌شود.

📁 مدیریت فایل‌ها
نام، حجم، فرمت، انقضا و تعداد دانلود؛ تغییر نام، تغییر اعتبار و حذف.

🔗 لینک‌های من — همهٔ لینک‌های فعال با زمان باقی‌مانده.
📊 وضعیت دانلود و آپلود — کارهای در حال انجام و آخرین کارها.
⚙️ تنظیمات — مدت اعتبار پیش‌فرض لینک‌های جدید.
💬 گفتگو با Muse — چت کن یا با زبان طبیعی دستور بده؛ مثلاً:
«فایل‌هام رو نشون بده»، «لینک آهنگ رو بده»، «فایل عکس رو حذف کن»،
«اسم آهنگ رو بذار ترانه»، «اعتبار لینک آهنگ رو بکن ۷ روز».

🔒 لینک هر فایل تصادفی و غیرقابل حدس است؛ فقط کسی که لینک را دارد می‌تواند دانلود کند. فایل‌ها بعد از انقضا خودکار حذف می‌شوند.
محدودیت تلگرام: فایل ارسالی به ربات تا ۲۰ مگابایت، فایل دانلودی از لینک تا ۵۰ مگابایت."""
WELCOME_TEXT="""سلام! 👋 به ربات تبدیل فایل به لینک و لینک به فایل خوش آمدی.

📤 فایل بفرست، لینک مستقیم بگیر.
📥 لینک بفرست، فایلش را همین‌جا تحویل بگیر.
💬 یا با Muse چت کن و فایل‌هات را با دستور طبیعی مدیریت کن.

از دکمه‌های پایین شروع کن 👇"""

def main_keyboard() -> dict:
    return {"keyboard":[[{"text":BTN_FILE_TO_LINK},{"text":BTN_LINK_TO_FILE}],
        [{"text":BTN_MY_FILES},{"text":BTN_MY_LINKS}],
        [{"text":BTN_STATUS},{"text":BTN_SETTINGS}],
        [{"text":BTN_CHAT},{"text":BTN_HELP}]],
        "resize_keyboard":True,"is_persistent":True}

URL_RE=re.compile(r"https?://[^\s<>\"']+",re.IGNORECASE)
TOKEN_RE=re.compile(r"^[A-Za-z0-9_-]{32,}$")

def extract_url(text: str):
    m=URL_RE.search(text or "")
    return m.group(0).rstrip(").,،؛") if m else None

def sanitize_filename(name, fallback="download.bin") -> str:
    name=urllib.parse.unquote(name or "").replace("\\","/").split("/")[-1]
    name=re.sub(r"[\x00-\x1f\x7f]","",name).strip().strip(".")
    name=re.sub(r'[<>:"|?*]',"_",name) or fallback
    if len(name)>180:
        stem,dot,ext=name.rpartition(".")
        name=(stem[:160]+dot+ext[:15]) if dot else name[:180]
    return name

def human_size(n: int) -> str:
    size=float(n)
    for unit in ("بایت","کیلوبایت","مگابایت","گیگابایت"):
        if size<1024 or unit=="گیگابایت":
            return f"{size:.1f} {unit}" if unit!="بایت" else f"{int(size)} {unit}"
        size/=1024
    return f"{size:.1f} گیگابایت"

def file_format(filename: str, mime_type: str="") -> str:
    ext=Path(filename).suffix.lstrip(".").upper()
    if ext: return ext
    g=mimetypes.guess_extension(mime_type or "")
    return g.lstrip(".").upper() if g else "نامشخص"

def ttl_label(hours: float) -> str:
    for v,label in TTL_OPTIONS:
        if abs(float(hours)-v)<0.01: return label
    return f"{hours:g} ساعت"

def remaining_label(expires_at: float, now=None) -> str:
    s=expires_at-(now if now is not None else time.time())
    if s<=0: return "منقضی شده"
    if s<3600: return f"{max(1,int(s//60))} دقیقهٔ دیگر"
    if s<48*3600: return f"{s/3600:.1f} ساعت دیگر"
    return f"{s/86400:.1f} روز دیگر"

def expiry_datetime_label(expires_at: float) -> str:
    tz=ZoneInfo("Asia/Tehran") if ZoneInfo else None
    try: return datetime.fromtimestamp(expires_at,tz=tz).strftime("%Y/%m/%d %H:%M")
    except Exception: return datetime.fromtimestamp(expires_at).strftime("%Y/%m/%d %H:%M")

def progress_bar(done: int,total: int,width: int=10) -> str:
    if total<=0: return "▓"*3+"░"*(width-3)
    f=min(width,int(width*done/total)); return "▓"*f+"░"*(width-f)

def normalize_share_link(url: str):
    p=urllib.parse.urlparse(url); host=(p.hostname or "").lower()
    q=urllib.parse.parse_qs(p.query)
    if host in {"drive.google.com","docs.google.com"}:
        m=re.search(r"/file/d/([A-Za-z0-9_-]+)",p.path)
        fid=m.group(1) if m else (q.get("id") or [None])[0]
        if fid: return f"https://drive.google.com/uc?export=download&id={fid}","Google Drive"
    if host.endswith("dropbox.com"):
        params={k:v[0] for k,v in q.items()}; params.pop("raw",None); params["dl"]="1"
        return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(params))),"Dropbox"
    if host=="github.com":
        m=re.match(r"^/([^/]+)/([^/]+)/blob/(.+)$",p.path)
        if m:
            o,r,rest=m.groups(); return f"https://raw.githubusercontent.com/{o}/{r}/{rest}","GitHub"
    if host in {"onedrive.live.com","1drv.ms"} or host.endswith("sharepoint.com"):
        enc=base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        return f"https://api.onedrive.com/v1.0/shares/u!{enc}/root/content","OneDrive"
    return url,None

def _is_public_ip(t: str) -> bool:
    try: ip=ipaddress.ip_address(t)
    except ValueError: return False
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)

_FAKE_IP_NET=ipaddress.ip_network("198.18.0.0/15")
def _is_vpn_fake_ip(t: str) -> bool:
    # بسیاری از VPNها (حالت TUN) برای دامنه‌ها آی‌پی ساختگی 198.18.x.x می‌دهند؛
    # این بازه شبکهٔ داخلی نیست و اتصال از داخل خود VPN به مقصد واقعی می‌رسد.
    try: return ipaddress.ip_address(t) in _FAKE_IP_NET
    except ValueError: return False

def validate_public_url(url: str, allow_private: bool=False) -> str:
    p=urllib.parse.urlparse(url)
    if p.scheme not in {"http","https"}: raise ValueError("فقط لینک‌های http و https پشتیبانی می‌شوند.")
    if not p.hostname: raise ValueError("لینک معتبر نیست.")
    if p.username or p.password: raise ValueError("لینک‌های دارای نام کاربری/رمز پشتیبانی نمی‌شوند.")
    if allow_private: return url
    host=p.hostname
    try: ipaddress.ip_address(host); ips=[host]; literal=True
    except ValueError:
        literal=False
        try: infos=socket.getaddrinfo(host,p.port or (443 if p.scheme=="https" else 80),proto=socket.IPPROTO_TCP)
        except socket.gaierror as e: raise ValueError("دامنهٔ لینک پیدا نشد.") from e
        ips=sorted({i[4][0] for i in infos})
    # آی‌پی ساختگی VPN فقط وقتی دامنه داده شده مجاز است، نه آی‌پی مستقیم
    if not ips or not all(_is_public_ip(i) or (not literal and _is_vpn_fake_ip(i)) for i in ips):
        raise ValueError("این لینک به آدرس داخلی/خصوصی اشاره می‌کند و مجاز نیست.")
    return url

def filename_from_headers(headers,url: str) -> str:
    d=headers.get("Content-Disposition","") if headers else ""
    m=re.search(r"filename\*\s*=\s*UTF-8''([^;]+)",d,re.IGNORECASE)
    if m: return sanitize_filename(m.group(1))
    m=re.search(r'filename\s*=\s*"?([^";]+)"?',d,re.IGNORECASE)
    if m: return sanitize_filename(m.group(1))
    name=urllib.parse.urlparse(url).path.rsplit("/",1)[-1]
    if name: return sanitize_filename(name)
    ct=(headers.get_content_type() if headers else "") or ""
    return f"download{mimetypes.guess_extension(ct) or '.bin'}"

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl): return None

def download_url(url,dest_dir: Path,max_bytes: int,allow_private=False,timeout=60,progress_callback=None):
    dest_dir.mkdir(parents=True,exist_ok=True)
    opener=urllib.request.build_opener(_NoRedirect); current=url
    for _ in range(8):
        validate_public_url(current,allow_private=allow_private)
        req=urllib.request.Request(current,headers={"User-Agent":"TelegramDownloadBot/3.0","Accept-Encoding":"identity"})
        try: response=opener.open(req,timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in {301,302,303,307,308}:
                loc=e.headers.get("Location")
                if not loc: raise ValueError("ریدایرکت لینک معتبر نیست.") from e
                current=urllib.parse.urljoin(current,loc); continue
            raise ValueError(f"دانلود ناموفق بود (HTTP {e.code}).") from e
        with response:
            ct=response.headers.get_content_type() or ""
            if "text/html" in ct and "drive.google.com" in current:
                raise ValueError("Google Drive برای این فایل تأییدیه می‌خواهد (معمولاً فایل‌های بزرگ). اشتراک را روی «هر کسی با لینک» بگذار و دوباره بفرست.")
            # صفحهٔ وب (مثل صفحهٔ یک اپ در فروشگاه) فایل مستقیم نیست
            path_name=urllib.parse.urlparse(current).path.rsplit("/",1)[-1]
            if "text/html" in ct and not response.headers.get("Content-Disposition") \
               and "." not in path_name:
                raise ValueError("این لینک یک صفحهٔ وب است، نه فایل مستقیم. لینک مستقیم دانلود فایل (مثلاً لینکی که به .zip یا .mp3 یا .pdf ختم می‌شود) یا لینک اشتراکی Drive/Dropbox بفرست.")
            length=response.headers.get("Content-Length")
            expected=int(length) if length and length.isdigit() else 0
            if expected>max_bytes:
                raise ValueError(f"حجم فایل ({human_size(expected)}) از سقف مجاز ({human_size(max_bytes)}) بیشتر است.")
            filename=filename_from_headers(response.headers,current)
            if "." not in filename:
                ext=mimetypes.guess_extension(ct)
                if ext: filename+=ext
            tmp=dest_dir/f".tmp-{secrets.token_hex(8)}"; total=0
            try:
                with open(tmp,"wb") as out:
                    while True:
                        chunk=response.read(1024*256)
                        if not chunk: break
                        total+=len(chunk)
                        if total>max_bytes: raise ValueError(f"حجم فایل از سقف مجاز ({human_size(max_bytes)}) بیشتر است.")
                        out.write(chunk)
                        if progress_callback: progress_callback(total,expected)
            except BaseException:
                tmp.unlink(missing_ok=True); raise
            final=dest_dir/filename; tmp.replace(final); return final,filename
    raise ValueError("تعداد ریدایرکت‌های لینک بیش از حد مجاز است.")

@dataclass
class StoredFile:
    token: str; filename: str; path: Path; size: int; expires_at: float; mime_type: str=""

def _read_meta(storage_dir: Path,token: str):
    try: return json.loads((storage_dir/token/"meta.json").read_text(encoding="utf-8"))
    except (ValueError,OSError): return None
def _write_meta(storage_dir: Path,token: str,meta: dict):
    (storage_dir/token/"meta.json").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf-8")

def store_file(source: Path,filename: str,storage_dir: Path,ttl_hours: float,mime_type: str="") -> StoredFile:
    token=secrets.token_urlsafe(32); entry=storage_dir/token; entry.mkdir(parents=True,exist_ok=False)
    safe=sanitize_filename(filename); dest=entry/safe; shutil.copyfile(source,dest)
    expires=time.time()+ttl_hours*3600
    mime=mime_type or mimetypes.guess_type(safe)[0] or "application/octet-stream"
    meta={"filename":safe,"size":dest.stat().st_size,"mime_type":mime,"created_at":time.time(),"expires_at":expires}
    _write_meta(storage_dir,token,meta)
    return StoredFile(token,safe,dest,meta["size"],expires,mime)

def load_stored(storage_dir: Path,token: str):
    if not TOKEN_RE.match(token or ""): return None
    entry=(storage_dir/token).resolve()
    if storage_dir.resolve() not in entry.parents: return None
    meta=_read_meta(storage_dir,token)
    if not meta: return None
    if time.time()>float(meta.get("expires_at",0)):
        shutil.rmtree(entry,ignore_errors=True); return None
    fp=entry/sanitize_filename(meta.get("filename",""))
    return (fp,meta) if fp.is_file() else None

def rename_stored_file(storage_dir: Path,token: str,new_name: str) -> str:
    meta=_read_meta(storage_dir,token)
    if not meta: raise ValueError("فایل پیدا نشد.")
    old=meta["filename"]; safe=sanitize_filename(new_name)
    if "." not in safe and "." in old: safe+=Path(old).suffix
    entry=storage_dir/token; op,np_=entry/old,entry/safe
    if op!=np_:
        if np_.exists(): raise ValueError("فایلی با این نام از قبل هست.")
        op.rename(np_)
    meta["filename"]=safe
    meta["mime_type"]=mimetypes.guess_type(safe)[0] or meta.get("mime_type") or "application/octet-stream"
    _write_meta(storage_dir,token,meta); return safe

def set_stored_expiry(storage_dir: Path,token: str,ttl_hours: float) -> float:
    meta=_read_meta(storage_dir,token)
    if not meta: raise ValueError("فایل پیدا نشد.")
    meta["expires_at"]=time.time()+ttl_hours*3600; _write_meta(storage_dir,token,meta)
    return meta["expires_at"]

def delete_stored(storage_dir: Path,token: str) -> bool:
    if not TOKEN_RE.match(token or ""): return False
    entry=storage_dir/token
    if entry.is_dir(): shutil.rmtree(entry,ignore_errors=True); return True
    return False

def cleanup_expired(storage_dir: Path) -> int:
    removed=0
    if not storage_dir.exists(): return 0
    for entry in storage_dir.iterdir():
        if not entry.is_dir() or entry.name.startswith("."): continue
        meta=_read_meta(storage_dir,entry.name)
        expired=(time.time()>float(meta.get("expires_at",0))) if meta else (time.time()-entry.stat().st_mtime>7*24*3600)
        if expired: shutil.rmtree(entry,ignore_errors=True); removed+=1
    return removed

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")

def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

def make_signed_token(bot_token: str,file_id: str,name: str,exp: float,size: int,mime: str) -> str:
    """توکن لینک بدون نیاز به ذخیره‌سازی: payload + امضای HMAC با کلید توکن ربات.
    خود توکن ربات هرگز در لینک نیست؛ فقط امضایش هست."""
    payload={"file_id":file_id,"name":sanitize_filename(name),"exp":int(exp),
             "size":int(size or 0),"mime":mime or "application/octet-stream"}
    payload_b64=_b64url_encode(json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-8"))
    sig=hmac.new(bot_token.encode("utf-8"),payload_b64.encode("ascii"),hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"

def verify_signed_token(bot_token: str,token: str,now=None):
    """payload معتبر و منقضی‌نشده را برمی‌گرداند؛ در غیر این صورت None."""
    try:
        payload_b64,sig_b64=(token or "").split(".",1)
        expected=hmac.new(bot_token.encode("utf-8"),payload_b64.encode("ascii"),hashlib.sha256).digest()
        if not hmac.compare_digest(expected,_b64url_decode(sig_b64)): return None
        payload=json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if not isinstance(payload,dict) or not payload.get("file_id"): return None
        if float(payload.get("exp",0))<=(now if now is not None else time.time()): return None
        return payload
    except Exception:
        return None

def webhook_secret(bot_token: str) -> str:
    """رمز وبهوک از توکن ربات مشتق می‌شود تا لازم نباشد جای دیگری ذخیره شود."""
    return hmac.new(bot_token.encode("utf-8"),b"telegram-webhook-secret",hashlib.sha256).hexdigest()

def build_link(base_url: str,stored,bot_token: str="") -> str:
    if isinstance(stored,dict) and stored.get("file_id") and bot_token:
        token=make_signed_token(bot_token,stored["file_id"],stored["filename"],
            stored["expires_at"],stored.get("size",0),stored.get("mime_type",""))
        return f"{base_url.rstrip('/')}/f/{token}"
    token=stored.token if isinstance(stored,StoredFile) else stored["token"]
    filename=stored.filename if isinstance(stored,StoredFile) else stored["filename"]
    return f"{base_url.rstrip('/')}/files/{token}/{urllib.parse.quote(filename)}"

class Registry:
    def __init__(self,storage_dir: Path,default_ttl_hours: float=48.0):
        self.storage_dir=storage_dir; self.path=storage_dir/"registry.json"
        self.default_ttl_hours=default_ttl_hours; self._lock=threading.RLock()
        self._data={"users":{},"files":{},"jobs":[]}; storage_dir.mkdir(parents=True,exist_ok=True)
        if self.path.exists():
            try:
                loaded=json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded,dict): self._data.update(loaded)
            except (ValueError,OSError): pass
    def _save(self):
        tmp=self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data,ensure_ascii=False),encoding="utf-8"); tmp.replace(self.path)
    def get_ttl(self,user_id: int) -> float:
        with self._lock: return float(self._data["users"].get(str(user_id),{}).get("ttl_hours",self.default_ttl_hours))
    def set_ttl(self,user_id: int,ttl_hours: float):
        with self._lock:
            self._data["users"].setdefault(str(user_id),{})["ttl_hours"]=ttl_hours; self._save()
    def add_file(self,user_id: int,stored: StoredFile,file_id: str="") -> dict:
        rec={"token":stored.token,"user_id":user_id,"filename":stored.filename,"size":stored.size,
             "mime_type":stored.mime_type,"created_at":time.time(),"expires_at":stored.expires_at,"downloads":0,
             "file_id":file_id}
        with self._lock: self._data["files"][stored.token]=rec; self._save()
        return dict(rec)
    def get_file(self,token: str,user_id=None):
        with self._lock:
            rec=self._data["files"].get(token)
            if not rec: return None
            if user_id is not None and rec["user_id"]!=user_id: return None
            if time.time()>rec["expires_at"]: return None
            return dict(rec)
    def find_by_file_id(self,file_id: str):
        """رکورد محلی متناظر با file_id تلگرام (حتی اگر منقضی شده باشد) یا None."""
        if not file_id: return None
        with self._lock:
            for rec in self._data["files"].values():
                if rec.get("file_id")==file_id: return dict(rec)
        return None
    def list_files(self,user_id: int):
        now=time.time()
        with self._lock:
            recs=[dict(r) for r in self._data["files"].values() if r["user_id"]==user_id and r["expires_at"]>now]
        return sorted(recs,key=lambda r:r["created_at"],reverse=True)
    def update_file(self,token: str,**changes):
        with self._lock:
            if token in self._data["files"]: self._data["files"][token].update(changes); self._save()
    def remove_file(self,token: str):
        with self._lock:
            if self._data["files"].pop(token,None) is not None: self._save()
    def increment_downloads(self,token: str):
        with self._lock:
            rec=self._data["files"].get(token)
            if rec: rec["downloads"]=int(rec.get("downloads",0))+1; self._save()
    def user_stats(self,user_id: int) -> dict:
        files=self.list_files(user_id)
        return {"count":len(files),"total_size":sum(r["size"] for r in files),
                "total_downloads":sum(int(r.get("downloads",0)) for r in files)}
    def prune_expired(self):
        now=time.time()
        with self._lock:
            expired=[t for t,r in self._data["files"].items() if r["expires_at"]<=now]
            for t in expired: del self._data["files"][t]
            if expired: self._save()
        return expired
    def add_job(self,user_id: int,kind: str,label: str) -> str:
        jid=secrets.token_hex(6)
        with self._lock:
            self._data["jobs"].append({"id":jid,"user_id":user_id,"kind":kind,"label":label,
                "status":"در حال انجام","progress":0,"created_at":time.time(),"updated_at":time.time(),"detail":""})
            self._data["jobs"]=self._data["jobs"][-100:]; self._save()
        return jid
    def update_job(self,job_id: str,**changes):
        with self._lock:
            for job in self._data["jobs"]:
                if job["id"]==job_id:
                    job.update(changes); job["updated_at"]=time.time(); self._save(); return
    def list_jobs(self,user_id: int,limit: int=5):
        with self._lock: jobs=[dict(j) for j in self._data["jobs"] if j["user_id"]==user_id]
        return sorted(jobs,key=lambda j:j["created_at"],reverse=True)[:limit]
    def active_jobs(self,user_id: int):
        return [j for j in self.list_jobs(user_id,limit=20) if j["status"]=="در حال انجام"]

def make_file_handler(storage_dir: Path,registry=None,bot=None):
    class Handler(BaseHTTPRequestHandler):
        server_version="DownloadBot/3.0"
        def log_message(self,fmt,*args):
            first=urllib.parse.urlparse(self.path).path.strip("/").split("/")[0]
            sys.stderr.write(f"{self.address_string()} {self.command} /{first}\n")
        def do_GET(self): self._serve(False)
        def do_HEAD(self): self._serve(True)
        def do_POST(self):
            parsed=urllib.parse.urlparse(self.path)
            if parsed.path!="/telegram-webhook" or bot is None:
                self.send_error(404,"Not Found"); return
            secret=self.headers.get("X-Telegram-Bot-Api-Secret-Token","")
            if not hmac.compare_digest(secret,webhook_secret(bot.config.bot_token)):
                self.send_error(401,"Unauthorized"); return
            try:
                length=int(self.headers.get("Content-Length") or 0)
                if length<=0 or length>1024*1024: raise ValueError("bad length")
                update=json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self.send_error(400,"Bad Request"); return
            # سریع جواب بده تا تلگرام دوباره نفرستد؛ پردازش در نخ جدا
            if update.get("message"):
                threading.Thread(target=bot._safe,args=(bot.handle_message,update["message"]),daemon=True).start()
            elif update.get("callback_query"):
                threading.Thread(target=bot._safe,args=(bot.handle_callback,update["callback_query"]),daemon=True).start()
            body=b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body))); self.end_headers()
            self.wfile.write(body)
        def _send_download_headers(self,filename,mime,size):
            ascii_name=filename.encode("ascii","ignore").decode() or "download"
            self.send_response(200)
            self.send_header("Content-Type",mime or "application/octet-stream")
            if size: self.send_header("Content-Length",str(size))
            self.send_header("Content-Disposition",f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{urllib.parse.quote(filename)}')
            self.send_header("X-Content-Type-Options","nosniff"); self.end_headers()
        def _serve(self,head_only: bool):
            parsed=urllib.parse.urlparse(self.path)
            if parsed.path in {"/","/health"}:
                body=b"ok"; self.send_response(200)
                self.send_header("Content-Type","text/plain; charset=utf-8")
                self.send_header("Content-Length",str(len(body))); self.end_headers()
                if not head_only: self.wfile.write(body)
                return
            parts=[p for p in parsed.path.split("/") if p]
            if len(parts)==2 and parts[0]=="f":
                self._serve_signed(parts[1],head_only); return
            if len(parts)<2 or parts[0]!="files": self.send_error(404,"Not Found"); return
            found=load_stored(storage_dir,parts[1])
            if not found:
                if registry: registry.remove_file(parts[1])
                self.send_error(404,"Link expired or not found"); return
            fp,meta=found; size=fp.stat().st_size; filename=meta.get("filename",fp.name)
            self._send_download_headers(filename,meta.get("mime_type"),size)
            if head_only: return
            if registry: registry.increment_downloads(parts[1])
            with open(fp,"rb") as fh: shutil.copyfileobj(fh,self.wfile,length=1024*256)
        def _serve_signed(self,token: str,head_only: bool):
            """لینک امضاشده: حتی بعد از پاک‌شدن دیسک Render هم از تلگرام می‌گیرد."""
            if bot is None: self.send_error(404,"Not Found"); return
            payload=verify_signed_token(bot.config.bot_token,token)
            if not payload: self.send_error(404,"Link expired or not found"); return
            # اگر نسخهٔ محلی هنوز هست، نام/انقضا/شمارش دانلود از همان باشد
            if registry:
                rec=registry.find_by_file_id(payload["file_id"])
                if rec:
                    found=load_stored(storage_dir,rec["token"])
                    if not found:
                        self.send_error(404,"Link expired or not found"); return
                    fp,meta=found
                    self._send_download_headers(meta.get("filename",fp.name),
                        meta.get("mime_type"),fp.stat().st_size)
                    if head_only: return
                    registry.increment_downloads(rec["token"])
                    with open(fp,"rb") as fh: shutil.copyfileobj(fh,self.wfile,length=1024*256)
                    return
            filename=sanitize_filename(payload.get("name",""))
            mime=payload.get("mime") or "application/octet-stream"
            size=int(payload.get("size") or 0)
            if head_only:
                self._send_download_headers(filename,mime,size); return
            try:
                response=bot.tg.open_telegram_file(payload["file_id"])
            except Exception as e:
                print(f"signed download error: {e}",file=sys.stderr,flush=True)
                self.send_error(502,"Could not fetch file from Telegram"); return
            with response:
                length=response.headers.get("Content-Length")
                self._send_download_headers(filename,mime,
                    int(length) if length and length.isdigit() else size)
                shutil.copyfileobj(response,self.wfile,length=1024*256)
    return Handler

def start_file_server(config: Config,registry=None,bot=None):
    config.storage_dir.mkdir(parents=True,exist_ok=True)
    server=ThreadingHTTPServer((config.host,config.port),make_file_handler(config.storage_dir,registry,bot))
    threading.Thread(target=server.serve_forever,daemon=True,name="file-server").start()
    return server

class Telegram:
    def __init__(self,config: Config):
        self.config=config; self._base=f"{config.telegram_api_base}/bot{config.bot_token}"
    def call(self,method: str,payload=None,timeout: int=70) -> dict:
        data=json.dumps(payload or {}).encode("utf-8")
        req=urllib.request.Request(f"{self._base}/{method}",data=data,headers={"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r: result=json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail=e.read().decode("utf-8","ignore")[:300]
            raise RuntimeError(f"Telegram {method} HTTP {e.code}: {detail}") from e
        if not result.get("ok"): raise RuntimeError(f"Telegram {method}: {result.get('description','unknown error')}")
        return result["result"]
    def send_message(self,chat_id,text,reply_markup=None,parse_mode=None) -> dict:
        p={"chat_id":chat_id,"text":text,"disable_web_page_preview":True}
        if reply_markup: p["reply_markup"]=reply_markup
        if parse_mode: p["parse_mode"]=parse_mode
        return self.call("sendMessage",p)
    def edit_message(self,chat_id,message_id,text,reply_markup=None,parse_mode=None):
        p={"chat_id":chat_id,"message_id":message_id,"text":text,"disable_web_page_preview":True}
        if reply_markup: p["reply_markup"]=reply_markup
        if parse_mode: p["parse_mode"]=parse_mode
        try: self.call("editMessageText",p)
        except RuntimeError: pass
    def answer_callback(self,callback_id,text=""):
        try: self.call("answerCallbackQuery",{"callback_query_id":callback_id,"text":text})
        except RuntimeError: pass
    def download_telegram_file(self,file_id,dest_dir: Path,progress_callback=None,expected_size=0) -> Path:
        info=self.call("getFile",{"file_id":file_id},timeout=30)
        url=f"{self.config.telegram_api_base}/file/bot{self.config.bot_token}/{info['file_path']}"
        dest_dir.mkdir(parents=True,exist_ok=True)
        dest=dest_dir/f".tg-{secrets.token_hex(8)}"; total=0
        with urllib.request.urlopen(url,timeout=120) as r, open(dest,"wb") as out:
            expected=expected_size or int(r.headers.get("Content-Length") or 0)
            while True:
                chunk=r.read(1024*256)
                if not chunk: break
                total+=len(chunk); out.write(chunk)
                if progress_callback: progress_callback(total,expected)
        return dest
    def open_telegram_file(self,file_id):
        """پاسخ HTTP فایل تلگرام را برای استریم به مرورگر برمی‌گرداند."""
        info=self.call("getFile",{"file_id":file_id},timeout=30)
        url=f"{self.config.telegram_api_base}/file/bot{self.config.bot_token}/{info['file_path']}"
        return urllib.request.urlopen(url,timeout=120)
    def send_document(self,chat_id,path: Path,filename: str,caption: str=""):
        boundary=f"----DownloadBot{secrets.token_hex(12)}"
        mime=mimetypes.guess_type(filename)[0] or "application/octet-stream"
        head=(f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
              f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n"
              f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{sanitize_filename(filename)}\"\r\n"
              f"Content-Type: {mime}\r\n\r\n").encode("utf-8")
        body=head+path.read_bytes()+f"\r\n--{boundary}--\r\n".encode("utf-8")
        req=urllib.request.Request(f"{self._base}/sendDocument",data=body,
            headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req,timeout=180) as r: result=json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail=e.read().decode("utf-8","ignore")[:300]
            raise RuntimeError(f"Telegram sendDocument HTTP {e.code}: {detail}") from e
        if not result.get("ok"): raise RuntimeError(f"Telegram sendDocument: {result.get('description')}")

def pick_attachment(message: dict):
    for key,default in (("document","file.bin"),("video","video.mp4"),("audio","audio.mp3"),
                        ("voice","voice.ogg"),("animation","animation.mp4"),
                        ("video_note","video_note.mp4"),("sticker","sticker.webp")):
        item=message.get(key)
        if item: return item["file_id"],sanitize_filename(item.get("file_name"),default),int(item.get("file_size") or 0),item.get("mime_type") or ""
    photos=message.get("photo")
    if photos:
        item=photos[-1]; return item["file_id"],"photo.jpg",int(item.get("file_size") or 0),"image/jpeg"
    return None

class ProgressReporter:
    def __init__(self,tg,chat_id,message_id,label):
        self.tg,self.chat_id,self.message_id,self.label=tg,chat_id,message_id,label
        self._last_time=0.0; self._last_percent=-1
    def update(self,done,total):
        percent=int(100*done/total) if total>0 else 0; now=time.time()
        if percent==self._last_percent or (now-self._last_time<2 and percent<100): return
        self._last_time,self._last_percent=now,percent
        self.tg.edit_message(self.chat_id,self.message_id,
            f"{self.label}\n{progress_bar(done,total)} {percent}٪\n{human_size(done)} از {human_size(total) if total>0 else 'نامشخص'}")

# ------------------------------------------------- گفتگو و دستور طبیعی

_FA_DIGITS=str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩","01234567890123456789")

def normalize_fa(text: str) -> str:
    text=(text or "").translate(_FA_DIGITS).lower()
    text=text.replace("ي","ی").replace("ك","ک").replace("‌"," ")
    text=re.sub(r"[؟?!.،,؛:«»\"'()\[\]]"," ",text)
    return re.sub(r"\s+"," ",text).strip()

def _clean_query(text: str, stop_words) -> str:
    words=[w for w in normalize_fa(text).split() if w not in stop_words]
    return " ".join(words).strip()

def parse_management_intent(text: str):
    """دستور طبیعی فارسی را به اقدام مدیریت فایل تبدیل می‌کند؛ وگرنه None."""
    t=normalize_fa(text)
    if not t: return None
    # تغییر نام: «اسم آهنگ رو بذار ترانه» / «تغییر نام آهنگ به ترانه»
    m=re.match(r"^(?:اسم|نام) (.+?) رو (?:بذار|بگذار|کن) (.+)$",t)
    if m: return {"action":"rename","query":m.group(1).strip(),"new_name":m.group(2).strip()}
    m=re.match(r"^تغییر نام (.+?) به (.+)$",t)
    if m: return {"action":"rename","query":m.group(1).strip(),"new_name":m.group(2).strip()}
    # اعتبار: «اعتبار لینک آهنگ رو بکن 7 روز»
    if "اعتبار" in t:
        m=re.search(r"(\d+(?:\.\d+)?)\s*(ساعت|روز)",t)
        if m:
            hours=float(m.group(1))*(24 if m.group(2)=="روز" else 1)
            query=_clean_query(t,{"اعتبار","لینک","فایل","رو","را","بکن","کن","بذار","بگذار",
                                  "ساعت","روز","تا","برای","تمدید","افزایش","بده"})
            query=re.sub(r"\d+(?:\.\d+)?","",query).strip()
            return {"action":"expiry","query":query,"hours":min(max(hours,1),720)}
    # حذف: «فایل آهنگ رو حذف کن» / «حذف آهنگ»
    if any(w in t for w in ("حذف","پاک کن","پاکش کن")):
        query=_clean_query(t,{"حذف","پاک","پاکش","کن","فایل","لینک","رو","را","لطفا","لطفاً"})
        return {"action":"delete","query":query}
    # فهرست‌ها و بخش‌ها
    if any(p in t for p in ("فایل هام","فایل هامو","فایل های من","لیست فایل","مدیریت فایل","فایل ها رو نشون","فایل ها را نشان")):
        return {"action":"files"}
    if any(p in t for p in ("لینک هام","لینک های من","لیست لینک")):
        return {"action":"links"}
    if "وضعیت" in t and any(w in t for w in ("دانلود","آپلود","ربات","کارها")):
        return {"action":"status"}
    if t in {"تنظیمات","تنظیمات رو نشون بده","تنظیمات را نشان بده"}:
        return {"action":"settings"}
    # لینک/اطلاعات یک فایل: «لینک آهنگ رو بده» / «اطلاعات فایل عکس»
    if any(w in t for w in ("لینک","اطلاعات","جزئیات","مشخصات")):
        query=_clean_query(t,{"لینک","اطلاعات","جزئیات","مشخصات","فایل","رو","را","بده",
                              "نشون","نشان","بفرست","لطفا","لطفاً","چیه","چیست"})
        if query: return {"action":"detail","query":query}
    return None

def find_file_by_query(files: list, query: str):
    """بهترین تطابق نام فایل با عبارت کاربر؛ خروجی (رکورد، امتیاز) یا (None,0)."""
    q=normalize_fa(query)
    if not q or not files: return None,0
    best,best_score=None,0
    q_words=set(q.split())
    for rec in files:
        name=normalize_fa(rec["filename"]); stem=normalize_fa(Path(rec["filename"]).stem)
        if q==name or q==stem: score=100
        elif q in name: score=80
        elif name in q or stem in q: score=70
        else:
            overlap=len(q_words & set(name.split()))
            score=overlap*20 if overlap else 0
        if score>best_score: best,best_score=rec,score
    return (best,best_score) if best_score>=20 else (None,0)

AI_SYSTEM_PROMPT="""تو Muse هستی، ایجنت شخصی و دوست صمیمی Sa، و الان داخل ربات تلگرام او (@SajjadFileBot) هستی.
فارسی، گرم، کوتاه و طبیعی جواب بده؛ مگر اینکه کاربر به زبان دیگری بنویسد.
این ربات فایل را به لینک مستقیم و لینک را به فایل تبدیل می‌کند و فایل‌ها را مدیریت می‌کند.
اگر کاربر مدیریت فایل خواست، بگو می‌تواند مستقیم دستور بدهد، مثلاً: «فایل‌هام رو نشون بده»، «لینک آهنگ رو بده»، «فایل عکس رو حذف کن»، «اسم آهنگ رو بذار ترانه»، «اعتبار لینک آهنگ رو بکن ۷ روز».
ادعا نکن که حافظهٔ اپ Muse یا دسترسی به گوشی/حساب‌های کاربر را داری؛ این نسخهٔ داخل ربات تلگرام است.
اگر چیزی را نمی‌دانی، صادقانه بگو."""

def ai_chat_completion(config: Config, history: list, user_text: str) -> str:
    """فراخوانی API سازگار با OpenAI (Groq/OpenRouter/Gemini و…)."""
    payload={"model":config.ai_model,
             "messages":[{"role":"system","content":AI_SYSTEM_PROMPT}]
                        +history[-10:]
                        +[{"role":"user","content":user_text}],
             "temperature":0.7,"max_tokens":800}
    req=urllib.request.Request(
        f"{config.ai_base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type":"application/json",
                 "Authorization":f"Bearer {config.ai_api_key}"})
    try:
        with urllib.request.urlopen(req,timeout=60) as r:
            result=json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail=e.read().decode("utf-8","ignore")[:200]
        raise RuntimeError(f"AI HTTP {e.code}: {detail}") from e
    return result["choices"][0]["message"]["content"].strip()

class Bot:
    def __init__(self,config: Config,registry=None):
        self.config=config; self.tg=Telegram(config)
        self.registry=registry or Registry(config.storage_dir,config.link_ttl_hours)
        self._state={}
        self._chat_history={}
    def _allowed(self,user_id): return not self.config.allowed_user_ids or user_id in self.config.allowed_user_ids
    def _deny(self,chat_id,user_id):
        self.tg.send_message(chat_id,f"این ربات خصوصی است و دسترسی نداری. 🔒\nشناسهٔ کاربری تو: {user_id}\nمدیر ربات می‌تواند این شناسه را به ALLOWED_USER_IDS اضافه کند.")
    def handle_message(self,message: dict):
        chat_id=message["chat"]["id"]; user_id=(message.get("from") or {}).get("id",chat_id)
        text=(message.get("text") or message.get("caption") or "").strip()
        attachment=pick_attachment(message)
        if not self._allowed(user_id): self._deny(chat_id,user_id); return
        if text.startswith(("/start","/menu")):
            self._state.pop(user_id,None)
            self.tg.send_message(chat_id,WELCOME_TEXT,reply_markup=main_keyboard()); return
        if text in {"/help",BTN_HELP}:
            self.tg.send_message(chat_id,HELP_TEXT,reply_markup=main_keyboard()); return
        if text in {"/cancel","لغو"}:
            self._state.pop(user_id,None)
            self.tg.send_message(chat_id,"لغو شد.",reply_markup=main_keyboard()); return
        if text==BTN_FILE_TO_LINK:
            self._state[user_id]={"action":"await_file"}
            self.tg.send_message(chat_id,f"📤 فایلت را بفرست (سند، عکس، فیلم، موسیقی، فایل فشرده و…).\nلینک مستقیم با اعتبار {ttl_label(self.registry.get_ttl(user_id))} تحویل می‌گیری.\nسقف حجم: {self.config.max_telegram_file_mb:g} مگابایت (محدودیت تلگرام)"); return
        if text==BTN_LINK_TO_FILE:
            self._state[user_id]={"action":"await_link"}
            self.tg.send_message(chat_id,f"📥 لینک مستقیم دانلود را بفرست.\nلینک اشتراکی Google Drive، Dropbox، OneDrive و GitHub هم قبول است.\nسقف حجم: {self.config.max_download_mb:g} مگابایت (محدودیت تلگرام)"); return
        if text in {BTN_MY_FILES,"/myfiles"}: self._show_files(chat_id,user_id,0); return
        if text in {BTN_MY_LINKS,"/links"}: self._show_links(chat_id,user_id,0); return
        if text in {BTN_STATUS,"/status"}: self._show_status(chat_id,user_id); return
        if text in {BTN_SETTINGS,"/settings"}: self._show_settings(chat_id,user_id); return
        if text in {BTN_CHAT,"/chat"}:
            self._state[user_id]={"action":"ai_chat"}
            if self.config.ai_api_key:
                self.tg.send_message(chat_id,"سلام! من Muse‌ام 💬\nباهام چت کن یا دستور بده؛ مثلاً:\n«فایل‌هام رو نشون بده»\n«لینک آهنگ رو بده»\n«فایل عکس رو حذف کن»\n«اعتبار لینک آهنگ رو بکن ۷ روز»")
            else:
                self.tg.send_message(chat_id,"سلام! من Muse‌ام 💬\nمدیریت فایل با دستور طبیعی همین حالا کار می‌کند؛ مثلاً «فایل‌هام رو نشون بده» یا «لینک آهنگ رو بده».\nبرای چت هوش مصنوعی، مدیر ربات باید کلید رایگان OpenRouter را در تنظیمات سرور بگذارد (AI_API_KEY).")
            return
        state=self._state.get(user_id,{})
        if state.get("action")=="rename" and text and not attachment:
            self._do_rename(chat_id,user_id,state["token"],text); return
        if attachment:
            self._state.pop(user_id,None); self._file_to_link(chat_id,user_id,attachment); return
        url=extract_url(text)
        if url:
            self._state.pop(user_id,None); self._link_to_file(chat_id,user_id,url); return
        if text and self._handle_natural(chat_id,user_id,text): return
        if text and (state.get("action")=="ai_chat" or self.config.ai_api_key):
            self._ai_reply(chat_id,user_id,text); return
        if text:
            self.tg.send_message(chat_id,"می‌تونم فایل‌هات رو با دستور طبیعی مدیریت کنم؛ مثلاً «فایل‌هام رو نشون بده».\nبرای چت، دکمهٔ «💬 گفتگو با Muse» رو بزن. فایل یا لینک هم بفرستی انجامش می‌دم 👇",reply_markup=main_keyboard()); return
        self.tg.send_message(chat_id,"فایل یا لینک بفرست، یا از دکمه‌های پایین انتخاب کن 👇",reply_markup=main_keyboard())
    def handle_callback(self,callback: dict):
        chat_id=callback["message"]["chat"]["id"]; message_id=callback["message"]["message_id"]
        user_id=callback["from"]["id"]; data=callback.get("data","")
        self.tg.answer_callback(callback["id"])
        if not self._allowed(user_id): self._deny(chat_id,user_id); return
        parts=data.split(":"); action=parts[0]
        if action=="files": self._show_files(chat_id,user_id,int(parts[1]),message_id)
        elif action=="links": self._show_links(chat_id,user_id,int(parts[1]),message_id)
        elif action=="file": self._show_file_detail(chat_id,user_id,parts[1],message_id)
        elif action=="ren":
            rec=self.registry.get_file(parts[1],user_id)
            if not rec: self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد."); return
            self._state[user_id]={"action":"rename","token":parts[1]}
            self.tg.send_message(chat_id,f"✏️ نام جدید «{rec['filename']}» را بفرست.\nاگر پسوند ننویسی، پسوند قبلی حفظ می‌شود. برای لغو: /cancel")
        elif action=="del":
            rec=self.registry.get_file(parts[1],user_id)
            if not rec: self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد."); return
            self.tg.edit_message(chat_id,message_id,f"🗑 «{rec['filename']}» حذف شود؟ لینکش هم از کار می‌افتد.",
                reply_markup={"inline_keyboard":[[{"text":"✅ بله، حذف کن","callback_data":f"delok:{parts[1]}"},
                {"text":"↩️ نه","callback_data":f"file:{parts[1]}"}]]})
        elif action=="delok":
            rec=self.registry.get_file(parts[1],user_id); name=rec["filename"] if rec else "فایل"
            if rec: delete_stored(self.config.storage_dir,parts[1]); self.registry.remove_file(parts[1])
            self.tg.edit_message(chat_id,message_id,f"🗑 «{name}» حذف شد.")
            self._show_files(chat_id,user_id,0)
        elif action=="exp": self._show_expiry_menu(chat_id,user_id,parts[1],message_id)
        elif action=="expset":
            hours,token=float(parts[1]),parts[2]
            if not self.registry.get_file(token,user_id):
                self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد."); return
            expires=set_stored_expiry(self.config.storage_dir,token,hours)
            self.registry.update_file(token,expires_at=expires)
            self._show_file_detail(chat_id,user_id,token,message_id,note=f"⏰ اعتبار لینک شد: {ttl_label(hours)}")
        elif action=="ttl":
            hours=float(parts[1]); self.registry.set_ttl(user_id,hours)
            self._show_settings(chat_id,user_id,message_id,note=f"✅ اعتبار پیش‌فرض لینک‌های جدید: {ttl_label(hours)}")
        elif action=="status": self._show_status(chat_id,user_id,message_id)
    def _page_slice(self,items,page):
        pages=max(1,(len(items)+PAGE_SIZE-1)//PAGE_SIZE); page=min(max(0,page),pages-1)
        return items[page*PAGE_SIZE:(page+1)*PAGE_SIZE],page,pages
    def _nav_row(self,kind,page,pages):
        row=[]
        if page>0: row.append({"text":"⬅️ قبلی","callback_data":f"{kind}:{page-1}"})
        if page<pages-1: row.append({"text":"بعدی ➡️","callback_data":f"{kind}:{page+1}"})
        return row
    def _send_or_edit(self,chat_id,text,markup=None,parse_mode=None,edit_message_id=None):
        if edit_message_id: self.tg.edit_message(chat_id,edit_message_id,text,reply_markup=markup,parse_mode=parse_mode)
        else: self.tg.send_message(chat_id,text,reply_markup=markup,parse_mode=parse_mode)
    def _show_files(self,chat_id,user_id,page=0,edit_message_id=None):
        files=self.registry.list_files(user_id)
        if not files:
            self._send_or_edit(chat_id,"📁 هنوز فایلی نداری.\nبا دکمهٔ «📤 تبدیل فایل به لینک» اولین فایلت را بفرست.",edit_message_id=edit_message_id); return
        items,page,pages=self._page_slice(files,page); stats=self.registry.user_stats(user_id)
        lines=[f"📁 مدیریت فایل‌ها — {stats['count']} فایل، مجموع {human_size(stats['total_size'])} (صفحهٔ {page+1} از {pages})","برای جزئیات و مدیریت، روی فایل بزن:"]
        buttons=[[{"text":f"📄 {r['filename']} ({human_size(r['size'])})","callback_data":f"file:{r['token']}"}] for r in items]
        nav=self._nav_row("files",page,pages)
        if nav: buttons.append(nav)
        self._send_or_edit(chat_id,"\n".join(lines),markup={"inline_keyboard":buttons},edit_message_id=edit_message_id)
    def _show_links(self,chat_id,user_id,page=0,edit_message_id=None):
        files=self.registry.list_files(user_id)
        if not files:
            self._send_or_edit(chat_id,"🔗 لینک فعالی نداری.",edit_message_id=edit_message_id); return
        if not self.config.base_url:
            self._send_or_edit(chat_id,"BASE_URL روی سرور تنظیم نشده و لینک عمومی ساخته نمی‌شود.",edit_message_id=edit_message_id); return
        items,page,pages=self._page_slice(files,page)
        lines=[f"🔗 لینک‌های من (صفحهٔ {page+1} از {pages})","روی هر لینک بزن تا کپی شود:"]; buttons=[]
        for rec in items:
            link=build_link(self.config.base_url,rec,self.config.bot_token)
            lines.append(f"\n📄 {html.escape(rec['filename'])} ({human_size(rec['size'])}) — انقضا: {remaining_label(rec['expires_at'])}")
            lines.append(f"<code>{html.escape(link)}</code>")
            buttons.append([{"text":"📋 کپی لینک","copy_text":{"text":link}},{"text":"⬇️ دانلود","url":link}])
        nav=self._nav_row("links",page,pages)
        if nav: buttons.append(nav)
        self._send_or_edit(chat_id,"\n".join(lines),markup={"inline_keyboard":buttons},parse_mode="HTML",edit_message_id=edit_message_id)
    def _file_detail_text_and_markup(self,record,note=""):
        link=build_link(self.config.base_url,record,self.config.bot_token) if self.config.base_url else None
        lines=([note] if note else [])+[
            f"📄 <b>{html.escape(record['filename'])}</b>",
            f"حجم: {human_size(record['size'])}",
            f"فرمت: {file_format(record['filename'],record.get('mime_type',''))}",
            f"تعداد دانلود: {record.get('downloads',0)}",
            f"انقضا: {expiry_datetime_label(record['expires_at'])} ({remaining_label(record['expires_at'])})"]
        buttons=[]
        if link:
            lines+=["","🔗 لینک مستقیم (برای کپی روی آن بزن):",f"<code>{html.escape(link)}</code>"]
            buttons.append([{"text":"📋 کپی لینک","copy_text":{"text":link}},{"text":"⬇️ دانلود","url":link}])
        buttons.append([{"text":"✏️ تغییر نام","callback_data":f"ren:{record['token']}"},
                        {"text":"⏰ تغییر اعتبار","callback_data":f"exp:{record['token']}"}])
        buttons.append([{"text":"🗑 حذف فایل","callback_data":f"del:{record['token']}"},
                        {"text":"↩️ فایل‌های من","callback_data":"files:0"}])
        return "\n".join(lines),{"inline_keyboard":buttons}
    def _show_file_detail(self,chat_id,user_id,token,message_id=None,note=""):
        rec=self.registry.get_file(token,user_id)
        if not rec: self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد یا منقضی شده است."); return
        text,markup=self._file_detail_text_and_markup(rec,note)
        self._send_or_edit(chat_id,text,markup=markup,parse_mode="HTML",edit_message_id=message_id)
    def _show_expiry_menu(self,chat_id,user_id,token,message_id):
        rec=self.registry.get_file(token,user_id)
        if not rec: self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد."); return
        buttons=[]; row=[]
        for hours,label in TTL_OPTIONS:
            row.append({"text":label,"callback_data":f"expset:{hours}:{token}"})
            if len(row)==3: buttons.append(row); row=[]
        if row: buttons.append(row)
        buttons.append([{"text":"↩️ بازگشت","callback_data":f"file:{token}"}])
        self.tg.edit_message(chat_id,message_id,f"⏰ اعتبار لینک «{rec['filename']}» از حالا چقدر باشد؟\nانقضای فعلی: {remaining_label(rec['expires_at'])}",
            reply_markup={"inline_keyboard":buttons})
    def _show_settings(self,chat_id,user_id,edit_message_id=None,note=""):
        current=self.registry.get_ttl(user_id); stats=self.registry.user_stats(user_id)
        lines=([note] if note else [])+["⚙️ تنظیمات",
            f"مدت اعتبار پیش‌فرض لینک‌های جدید: {ttl_label(current)}",
            f"فایل‌های فعال: {stats['count']} از {self.config.max_files_per_user}",
            f"فضای استفاده‌شده: {human_size(stats['total_size'])} از {human_size(int(self.config.max_storage_per_user_mb*1024*1024))}",
            "","اعتبار پیش‌فرض را انتخاب کن:"]
        buttons=[]; row=[]
        for hours,label in TTL_OPTIONS:
            mark="✅ " if abs(current-hours)<0.01 else ""
            row.append({"text":f"{mark}{label}","callback_data":f"ttl:{hours}"})
            if len(row)==3: buttons.append(row); row=[]
        if row: buttons.append(row)
        self._send_or_edit(chat_id,"\n".join(lines),markup={"inline_keyboard":buttons},edit_message_id=edit_message_id)
    def _show_status(self,chat_id,user_id,edit_message_id=None):
        stats=self.registry.user_stats(user_id); active=self.registry.active_jobs(user_id); recent=self.registry.list_jobs(user_id,5)
        lines=["📊 وضعیت دانلود و آپلود",
               f"فایل‌های فعال: {stats['count']} ({human_size(stats['total_size'])})",
               f"مجموع دانلود از لینک‌های تو: {stats['total_downloads']}"]
        if active:
            lines.append("\n⏳ در حال انجام:")
            for j in active: lines.append(f"• {j['kind']}: {j['label']} — {j['progress']}٪")
        if recent:
            lines.append("\n🕘 آخرین کارها:")
            for j in recent:
                icon={"انجام شد":"✅","ناموفق":"❌"}.get(j["status"],"⏳")
                lines.append(f"{icon} {j['kind']}: {j['label']} — {j['status']}")
        else: lines.append("\nهنوز کاری انجام نشده است.")
        self._send_or_edit(chat_id,"\n".join(lines),
            markup={"inline_keyboard":[[{"text":"🔄 به‌روزرسانی","callback_data":"status"}]]},
            edit_message_id=edit_message_id)
    def _handle_natural(self,chat_id,user_id,text) -> bool:
        intent=parse_management_intent(text)
        if not intent: return False
        action=intent["action"]
        if action=="files": self._show_files(chat_id,user_id,0); return True
        if action=="links": self._show_links(chat_id,user_id,0); return True
        if action=="status": self._show_status(chat_id,user_id); return True
        if action=="settings": self._show_settings(chat_id,user_id); return True
        files=self.registry.list_files(user_id)
        record,score=find_file_by_query(files,intent.get("query",""))
        if not record:
            self.tg.send_message(chat_id,f"فایلی شبیه «{intent.get('query','')}» پیدا نکردم. 🤔\nاز «📁 مدیریت فایل‌ها» اسم دقیقش رو ببین.")
            return True
        if action=="detail":
            self._show_file_detail(chat_id,user_id,record["token"]); return True
        if action=="delete":
            self.tg.send_message(chat_id,f"🗑 «{record['filename']}» حذف شود؟ لینکش هم از کار می‌افتد.",
                reply_markup={"inline_keyboard":[[{"text":"✅ بله، حذف کن","callback_data":f"delok:{record['token']}"},
                {"text":"↩️ نه","callback_data":f"file:{record['token']}"}]]})
            return True
        if action=="rename":
            self._do_rename(chat_id,user_id,record["token"],intent["new_name"]); return True
        if action=="expiry":
            expires=set_stored_expiry(self.config.storage_dir,record["token"],intent["hours"])
            self.registry.update_file(record["token"],expires_at=expires)
            self._show_file_detail(chat_id,user_id,record["token"],
                note=f"⏰ اعتبار لینک «{record['filename']}» شد: {ttl_label(intent['hours'])}")
            return True
        return False
    def _ai_reply(self,chat_id,user_id,text):
        if not self.config.ai_api_key:
            self.tg.send_message(chat_id,"برای چت هوش مصنوعی هنوز کلید API تنظیم نشده. 🔑\nمدیر ربات می‌تونه کلید رایگان OpenRouter رو از openrouter.ai/keys بگیره و در تنظیمات سرور بذاره: AI_API_KEY\nتا اون موقع مدیریت فایل با دستور طبیعی کار می‌کنه؛ مثلاً «فایل‌هام رو نشون بده».")
            return
        history=self._chat_history.setdefault(user_id,[])
        try:
            reply=ai_chat_completion(self.config,history,text)
        except Exception as e:
            self.tg.send_message(chat_id,f"الان نتونستم جواب بدم 😕\nممکنه سقف رایگان API تموم شده باشه یا اینترنت قطع باشه.\nجزئیات: {e}")
            return
        history.append({"role":"user","content":text})
        history.append({"role":"assistant","content":reply})
        self._chat_history[user_id]=history[-20:]
        for i in range(0,len(reply),4000):
            self.tg.send_message(chat_id,reply[i:i+4000])
    def _do_rename(self,chat_id,user_id,token,new_name):
        self._state.pop(user_id,None); rec=self.registry.get_file(token,user_id)
        if not rec: self.tg.send_message(chat_id,"این فایل دیگر وجود ندارد."); return
        try: safe=rename_stored_file(self.config.storage_dir,token,new_name)
        except ValueError as e: self.tg.send_message(chat_id,f"نشد 😕\n{e}"); return
        self.registry.update_file(token,filename=safe,mime_type=mimetypes.guess_type(safe)[0] or rec.get("mime_type",""))
        self._show_file_detail(chat_id,user_id,token,note=f"✏️ نام فایل شد: {safe}")
    def _file_to_link(self,chat_id,user_id,attachment):
        file_id,filename,size,mime=attachment
        max_bytes=int(self.config.max_telegram_file_mb*1024*1024)
        if size>max_bytes:
            self.tg.send_message(chat_id,f"این فایل {human_size(size)} است و از سقف تلگرام برای ربات‌ها ({human_size(max_bytes)}) بزرگ‌تر است. 🙏"); return
        stats=self.registry.user_stats(user_id)
        if stats["count"]>=self.config.max_files_per_user:
            self.tg.send_message(chat_id,f"به سقف {self.config.max_files_per_user} فایل رسیده‌ای. از «📁 مدیریت فایل‌ها» چند فایل قدیمی را حذف کن."); return
        if stats["total_size"]+size>self.config.max_storage_per_user_mb*1024*1024:
            self.tg.send_message(chat_id,"فضای ذخیره‌سازی‌ات پر شده است. از «📁 مدیریت فایل‌ها» فایل‌های قدیمی را حذف کن."); return
        job_id=self.registry.add_job(user_id,"آپلود فایل",filename)
        progress=self.tg.send_message(chat_id,f"📤 در حال دریافت «{filename}» از تلگرام… ⏳")
        reporter=ProgressReporter(self.tg,chat_id,progress["message_id"],f"📤 در حال دریافت «{filename}»")
        downloaded=None
        try:
            downloaded=self.tg.download_telegram_file(file_id,self.config.storage_dir/".incoming",
                progress_callback=lambda done,total:(reporter.update(done,total),
                    self.registry.update_job(job_id,progress=int(100*done/total) if total else 0)),
                expected_size=size)
            stored=store_file(downloaded,filename,self.config.storage_dir,self.registry.get_ttl(user_id),mime)
            record=self.registry.add_file(user_id,stored,file_id=file_id)
        except Exception as e:
            self.registry.update_job(job_id,status="ناموفق",detail=str(e)[:200])
            self.tg.edit_message(chat_id,progress["message_id"],f"نشد 😕\n{e}"); return
        finally:
            if downloaded: downloaded.unlink(missing_ok=True)
        self.registry.update_job(job_id,status="انجام شد",progress=100)
        if self.config.base_url:
            text,markup=self._file_detail_text_and_markup(record,note="✅ لینک مستقیمت آماده است:")
            self.tg.edit_message(chat_id,progress["message_id"],text,reply_markup=markup,parse_mode="HTML")
        else:
            self.tg.edit_message(chat_id,progress["message_id"],"فایل ذخیره شد، ولی BASE_URL روی سرور تنظیم نشده و لینک عمومی نمی‌توانم بدهم.")
    def _link_to_file(self,chat_id,user_id,url):
        direct,service=normalize_share_link(url)
        max_bytes=int(self.config.max_download_mb*1024*1024)
        label=service or urllib.parse.urlparse(url).hostname or "لینک"
        job_id=self.registry.add_job(user_id,"دانلود از لینک",label)
        progress=self.tg.send_message(chat_id,f"📥 در حال دانلود از {label}… ⏳" if service else "📥 در حال دانلود از لینک… ⏳")
        reporter=ProgressReporter(self.tg,chat_id,progress["message_id"],"📥 در حال دانلود")
        tmp_dir=self.config.storage_dir/".downloads"/secrets.token_hex(8); filename=""
        try:
            path,filename=download_url(direct,tmp_dir,max_bytes,allow_private=self.config.allow_private_urls,
                progress_callback=lambda done,total:(reporter.update(done,total),
                    self.registry.update_job(job_id,progress=int(100*done/total) if total else 0)))
            self.registry.update_job(job_id,label=filename)
            self.tg.edit_message(chat_id,progress["message_id"],f"📤 دانلود تمام شد؛ در حال ارسال «{filename}» به تلگرام… ⏳")
            self.tg.send_document(chat_id,path,filename,
                caption=f"✅ {filename}\nحجم: {human_size(path.stat().st_size)} | فرمت: {file_format(filename)}")
        except ValueError as e:
            self.registry.update_job(job_id,status="ناموفق",detail=str(e)[:200])
            self.tg.edit_message(chat_id,progress["message_id"],f"نشد 😕\n{e}"); return
        except Exception as e:
            self.registry.update_job(job_id,status="ناموفق",detail=str(e)[:200])
            self.tg.edit_message(chat_id,progress["message_id"],
                f"دانلود یا ارسال فایل ناموفق بود 😕\nممکن است لینک مستقیم نباشد، نیاز به ورود داشته باشد یا حجمش زیاد باشد.\nجزئیات: {e}"); return
        finally:
            shutil.rmtree(tmp_dir,ignore_errors=True)
        self.registry.update_job(job_id,status="انجام شد",progress=100)
        self.tg.edit_message(chat_id,progress["message_id"],f"✅ «{filename}» دانلود و ارسال شد.")
    def setup_webhook(self):
        url=f"{self.config.base_url}/telegram-webhook"
        try:
            self.tg.call("setWebhook",{"url":url,"secret_token":webhook_secret(self.config.bot_token),
                "allowed_updates":["message","callback_query"]},timeout=20)
            print(f"Webhook set: {url}",flush=True)
        except Exception as e:
            print(f"WARNING: setWebhook failed: {e}",file=sys.stderr,flush=True)
    def delete_webhook(self):
        try: self.tg.call("deleteWebhook",{},timeout=20)
        except Exception as e:
            print(f"WARNING: deleteWebhook failed: {e}",file=sys.stderr,flush=True)
    def run_forever(self):
        try:
            me=self.tg.call("getMe",timeout=20); print(f"Bot @{me.get('username')} started.",flush=True)
        except Exception as e:
            print(f"WARNING: getMe failed (token/network?): {e}",file=sys.stderr,flush=True)
        if not self.config.base_url:
            print("WARNING: BASE_URL is empty; file links will not be public.",file=sys.stderr,flush=True)
        if self.config.webhook:
            if self.config.base_url: self.setup_webhook()
            else: print("WARNING: webhook mode but BASE_URL/RENDER_EXTERNAL_URL empty.",file=sys.stderr,flush=True)
            while True: time.sleep(3600)
        self.delete_webhook()
        offset=None
        while True:
            try:
                updates=self.tg.call("getUpdates",{"offset":offset,"timeout":50,
                    "allowed_updates":["message","callback_query"]},timeout=70)
            except Exception as e:
                print(f"getUpdates error: {e}",file=sys.stderr,flush=True); time.sleep(5); continue
            for update in updates:
                offset=update["update_id"]+1
                if update.get("message"):
                    threading.Thread(target=self._safe,args=(self.handle_message,update["message"]),daemon=True).start()
                elif update.get("callback_query"):
                    threading.Thread(target=self._safe,args=(self.handle_callback,update["callback_query"]),daemon=True).start()
    def _safe(self,handler,payload):
        try: handler(payload)
        except Exception as e: print(f"handle error: {e}",file=sys.stderr,flush=True)

def cleanup_loop(storage_dir: Path,registry: Registry):
    while True:
        try:
            for token in registry.prune_expired(): delete_stored(storage_dir,token)
            removed=cleanup_expired(storage_dir)
            if removed: print(f"Cleaned {removed} expired file(s).",flush=True)
        except Exception as e: print(f"cleanup error: {e}",file=sys.stderr,flush=True)
        time.sleep(3600)

def main() -> int:
    config=Config.from_env()
    if not config.bot_token:
        print("BOT_TOKEN is not set. Set it in the environment (Render: Environment > BOT_TOKEN).",file=sys.stderr); return 2
    config.storage_dir.mkdir(parents=True,exist_ok=True)
    registry=Registry(config.storage_dir,config.link_ttl_hours)
    bot=Bot(config,registry)
    server=start_file_server(config,registry,bot)
    print(f"File server on http://{config.host}:{config.port} (public base: {config.base_url or 'NOT SET'})",flush=True)
    threading.Thread(target=cleanup_loop,args=(config.storage_dir,registry),daemon=True,name="cleanup").start()
    try: bot.run_forever()
    except KeyboardInterrupt: server.shutdown()
    return 0

if __name__=="__main__":
    raise SystemExit(main())
