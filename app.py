"""Kur'an Öğreniyorum: tek dosyalık Streamlit uygulaması.

Çalıştırma:  streamlit run app.py
"""
import base64
import copy
import json
import random
import re
import threading
import time
from datetime import date, datetime, timedelta
from math import asin, atan2, cos, degrees, radians, sin, sqrt
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st


# ======================================================================
# utils.py
# ======================================================================
# Ortak yardımcılar: ilerleme kaydı, API çağrıları, Arapça metin gösterimi.


API = "https://api.alquran.cloud/v1"
GH_ARALIK = 15  # sık değişen zikir sayımı için GitHub'a en az bu kadar saniyede bir yaz


# ---------- İlerleme kaydı ----------
# Yerel dosya her zaman yazılır. GitHub ayarlıysa (secrets) ilerleme ayrıca depodaki
# "veri" dalına progress/<profil>.json olarak kaydedilir ve açılışta oradan okunur.
def _profil() -> str:
    ad = str(st.session_state.get("profil", "ben")).lower()
    return re.sub(r"[^a-z0-9_-]", "", ad)[:30] or "ben"


def _yerel(profil: str) -> Path:
    return Path(__file__).parent / ("progress.json" if profil == "ben" else f"progress_{profil}.json")


def _gh():
    try:
        c = {"token": st.secrets["GITHUB_TOKEN"], "repo": st.secrets["GITHUB_REPO"]}
    except Exception:
        return None
    try:
        c["branch"] = st.secrets["GITHUB_BRANCH"]
    except Exception:
        c["branch"] = "veri"
    return c


def _gh_url(c, yol=""):
    return f"https://api.github.com/repos/{c['repo']}" + (f"/{yol}" if yol else "")


def _gh_h(c):
    return {"Authorization": f"Bearer {c['token']}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _gh_dal_hazirla(c):
    r = requests.get(_gh_url(c, f"git/ref/heads/{c['branch']}"), headers=_gh_h(c), timeout=15)
    if r.status_code == 200:
        return
    if r.status_code != 404:
        r.raise_for_status()
    depo = requests.get(_gh_url(c), headers=_gh_h(c), timeout=15)
    depo.raise_for_status()
    ana = depo.json()["default_branch"]
    ref = requests.get(_gh_url(c, f"git/ref/heads/{ana}"), headers=_gh_h(c), timeout=15)
    ref.raise_for_status()
    p = requests.post(
        _gh_url(c, "git/refs"), headers=_gh_h(c), timeout=15,
        json={"ref": f"refs/heads/{c['branch']}", "sha": ref.json()["object"]["sha"]},
    )
    p.raise_for_status()


def _gh_oku(c, profil):
    r = requests.get(_gh_url(c, f"contents/progress/{profil}.json"), headers=_gh_h(c), params={"ref": c["branch"]}, timeout=15)
    if r.status_code == 404:
        return {}, None
    r.raise_for_status()
    j = r.json()
    return json.loads(base64.b64decode(j["content"]).decode("utf-8")), j["sha"]


def _gh_yaz(c, profil, veri, sha):
    _gh_dal_hazirla(c)
    yol = _gh_url(c, f"contents/progress/{profil}.json")
    govde = {
        "message": f"ilerleme: {profil}",
        "content": base64.b64encode(json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8")).decode(),
        "branch": c["branch"],
    }
    if sha:
        govde["sha"] = sha
    r = requests.put(yol, headers=_gh_h(c), json=govde, timeout=20)
    if r.status_code in (409, 422):  # sha eskimiş: güncelini alıp son yazan kazanır
        _, yeni_sha = _gh_oku(c, profil)
        if yeni_sha:
            govde["sha"] = yeni_sha
        r = requests.put(yol, headers=_gh_h(c), json=govde, timeout=20)
    r.raise_for_status()
    return r.json()["content"]["sha"]


def _yukle() -> dict:
    ss = st.session_state
    p = _profil()
    if ss.get("_prog_profil") == p and "_prog" in ss:
        return ss["_prog"]
    veri, sha, durum = {}, None, "yerel"
    c = _gh()
    if c:
        try:
            veri, sha = _gh_oku(c, p)
            durum = "bulut"
        except Exception as e:
            durum = "hata"
            ss["_prog_hata"] = str(e)[:150]
    if durum != "bulut":
        try:
            veri = json.loads(_yerel(p).read_text(encoding="utf-8"))
        except Exception:
            veri = {}
    ss["_prog"] = veri
    ss["_prog_profil"] = p
    ss["_prog_sha"] = sha
    ss["_prog_durum"] = durum
    ss["_prog_kirli"] = False
    ss["_prog_son"] = 0.0
    return veri


def kaydet_bulut() -> bool:
    """Bekleyen değişiklikleri GitHub'a yazar."""
    ss = st.session_state
    c = _gh()
    if not c or ss.get("_prog_durum") != "bulut" or not ss.get("_prog_kirli"):
        return False
    try:
        ss["_prog_sha"] = _gh_yaz(c, ss["_prog_profil"], ss["_prog"], ss.get("_prog_sha"))
        ss["_prog_kirli"] = False
        ss["_prog_son"] = time.time()
        ss["_prog_yaz_hata"] = ""
        return True
    except Exception as e:
        ss["_prog_yaz_hata"] = str(e)[:150]
        return False


_ARKA = {"calisiyor": False, "sonuc": None}


def _arka_yaz(c, profil, veri, sha):
    """GitHub yazımı ayrı iş parçacığında yapılır, böylece dokunuşlar beklemez."""
    try:
        _ARKA["sonuc"] = ("ok", profil, _gh_yaz(c, profil, veri, sha), time.time())
    except Exception as e:
        _ARKA["sonuc"] = ("hata", profil, str(e)[:150], time.time())
    finally:
        _ARKA["calisiyor"] = False


def kaydet_bulut_arka() -> None:
    """kaydet_bulut'un engellemeyen sürümü: yazımı arka planda başlatır (zikir sayımı gibi sık değişen veriler için)."""
    ss = st.session_state
    sonuc = _ARKA.get("sonuc")
    if sonuc and sonuc[1] == ss.get("_prog_profil"):
        _ARKA["sonuc"] = None
        if sonuc[0] == "ok":
            ss["_prog_sha"] = sonuc[2]
            ss["_prog_yaz_hata"] = ""
        else:
            ss["_prog_kirli"] = True
            ss["_prog_yaz_hata"] = sonuc[2]
    c = _gh()
    if not c or ss.get("_prog_durum") != "bulut" or not ss.get("_prog_kirli") or _ARKA["calisiyor"]:
        return
    _ARKA["calisiyor"] = True
    ss["_prog_kirli"] = False
    ss["_prog_son"] = time.time()
    threading.Thread(target=_arka_yaz, args=(c, ss["_prog_profil"], copy.deepcopy(ss["_prog"]), ss.get("_prog_sha")), daemon=True).start()


def get_prog(key: str, default=None):
    return copy.deepcopy(_yukle().get(key, default))


def set_prog(key: str, value) -> None:
    ss = st.session_state
    veri = _yukle()
    veri[key] = value
    try:
        _yerel(ss["_prog_profil"]).write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    ss["_prog_kirli"] = True
    if key in ("zikir", "hatim_ilerleme"):
        if time.time() - ss.get("_prog_son", 0) >= GH_ARALIK:
            kaydet_bulut_arka()
        return
    kaydet_bulut()


def today() -> str:
    return date.today().isoformat()


# ---------- API ----------
@st.cache_data(ttl=60 * 60 * 24, show_spinner=False)
def api_get(path: str) -> dict:
    r = requests.get(f"{API}{path}", timeout=20)
    r.raise_for_status()
    return r.json()["data"]


@st.cache_data(ttl=60 * 30, show_spinner=False)
def get_json(url: str, params: tuple = ()) -> dict:
    r = requests.get(url, params=dict(params), timeout=20)
    r.raise_for_status()
    return r.json()


# ---------- Gösterim ----------
def arabic(text: str, size: float = 2.0, center: bool = False) -> None:
    align = "center" if center else "right"
    st.markdown(
        f'<div class="ar" style="font-size:{size}rem;text-align:{align}">{text}</div>',
        unsafe_allow_html=True,
    )


def dua_block(title: str, ar: str, okunus: str, anlam: str, size: float = 1.8) -> None:
    with st.container(border=True):
        st.markdown(f"**{title}**")
        arabic(ar, size)
        st.markdown(f"*Okunuşu:* {okunus}")
        st.markdown(f"*Anlamı:* {anlam}")


# Besmele, ayet 1'in başında geliyorsa ayrı gösterilir
def strip_bismillah(text: str, surah_no: int, ayah_in_surah: int) -> str:
    if ayah_in_surah == 1 and surah_no not in (1, 9):
        parts = text.split()
        if len(parts) > 4:
            return " ".join(parts[4:])
    return text


# ======================================================================
# data/harfler.py
# ======================================================================
# Elifba verileri: (harf, ad, ses, kalın mı, ipucu)

HARFLER = [
    ("ا", "Elif", "'", False, "Hemze taşıyıcısıdır. Harekeyle birlikte a, i, u gibi okunur."),
    ("ب", "Be", "b", False, ""),
    ("ت", "Te", "t", False, ""),
    ("ث", "Se", "s", False, "Dil ucu üst dişlerin arasına hafifçe çıkarılarak okunur (İngilizce 'think')."),
    ("ج", "Cim", "c", False, ""),
    ("ح", "Ha", "h", False, "Boğazın ortasından, nefes verir gibi hırıltısız okunur. Türkçedeki h'den daha derindir."),
    ("خ", "Hı", "h", True, "Gırtlaktan, hırıltılı çıkar; Almanca 'Bach' sesine benzer."),
    ("د", "Dal", "d", False, ""),
    ("ذ", "Zel", "z", False, "Dil ucu dişlerin arasındadır (İngilizce 'this')."),
    ("ر", "Ra", "r", False, ""),
    ("ز", "Ze", "z", False, ""),
    ("س", "Sin", "s", False, ""),
    ("ش", "Şın", "ş", False, ""),
    ("ص", "Sad", "s", True, "Kalın okunan s'dir, ağız dolu ses çıkar."),
    ("ض", "Dad", "d", True, "Kalın okunan d'dir; dilin yan kenarı üst azı dişlerine değer."),
    ("ط", "Tı", "t", True, "Kalın okunan t'dir."),
    ("ظ", "Zı", "z", True, "Kalın okunan zel'dir, dil dişlerin arasındadır."),
    ("ع", "Ayn", "'", False, "Boğazın derininden çıkan sestir, Türkçede karşılığı yoktur. Hocadan dinleyerek öğrenin."),
    ("غ", "Gayn", "g", True, "Gargara yapar gibi boğazdan, Fransızca 'r' sesine yakın okunur."),
    ("ف", "Fe", "f", False, ""),
    ("ق", "Kaf", "k", True, "Dilin arkasından, boğaza yakın yerden çıkan kalın k'dir."),
    ("ك", "Kef", "k", False, "İnce k'dir."),
    ("ل", "Lam", "l", False, ""),
    ("م", "Mim", "m", False, ""),
    ("ن", "Nun", "n", False, ""),
    ("ه", "He", "h", False, "Nefes verir gibi hafif h."),
    ("و", "Vav", "v", False, "Harekesiz uzatma harfi olduğunda 'u' gibi uzatılır."),
    ("ي", "Ye", "y", False, "Harekesiz uzatma harfi olduğunda 'i' gibi uzatılır."),
]

# Kendinden sonraki harfe bağlanmayan harfler
BAGLANMAZ = set("ادذرزو")

TATWEEL = "ـ"


def sekiller(h: str):
    """(ayrı, başta, ortada, sonda)"""
    if h in BAGLANMAZ:
        return h, h, TATWEEL + h, TATWEEL + h
    return h, h + TATWEEL, TATWEEL + h + TATWEEL, TATWEEL + h


# Harekeler: (işaret, ad, okunuş, açıklama)
HAREKELER = [
    ("َ", "Üstün", "e / a", "Harfin üstüne konur. Kısa 'e' (kalın harflerde 'a') sesi verir."),
    ("ِ", "Esre", "i / ı", "Harfin altına konur. Kısa 'i' (kalın harflerde 'ı') sesi verir."),
    ("ُ", "Ötre", "u", "Harfin üstüne konan küçük vav gibi işarettir. Kısa 'u' sesi verir."),
    ("ْ", "Cezm", "(sessiz)", "Harfin ünsüz okunduğunu, sesli çıkarılmadığını gösterir."),
    ("ّ", "Şedde", "(çift harf)", "Harfin iki kez, vurgulu okunacağını gösterir."),
    ("ً", "Tenvin (ᵃn)", "-en / -an", "Kelime sonunda 'an' sesi verir."),
    ("ٍ", "Tenvin (ⁱn)", "-in", "Kelime sonunda 'in' sesi verir."),
    ("ٌ", "Tenvin (ᵘn)", "-un", "Kelime sonunda 'un' sesi verir."),
    ("ٰ", "Dik üstün", "â", "Küçük dik elif; sesi uzatır (med)."),
    ("ٓ", "Med", "uzatma", "Sesin uzun okunacağını gösterir."),
]


# ======================================================================
# data/esma.py
# ======================================================================
# Esmâ-ül Hüsnâ: (Arapça, okunuş, anlam). Sıra numarası liste sırasıdır.

ESMA = [
    ("اللَّهُ", "Allah", "Bütün güzel isimlerin sahibi, ibadete layık tek ilah"),
    ("الرَّحْمَنُ", "Er-Rahmân", "Dünyada bütün yaratılmışlara merhamet eden"),
    ("الرَّحِيمُ", "Er-Rahîm", "Âhirette müminlere merhamet eden"),
    ("الْمَلِكُ", "El-Melik", "Mülkün ve her şeyin gerçek sahibi"),
    ("الْقُدُّوسُ", "El-Kuddûs", "Her türlü eksiklikten uzak, pek mukaddes"),
    ("السَّلَامُ", "Es-Selâm", "Esenlik veren, her türlü ayıp ve eksiklikten uzak"),
    ("الْمُؤْمِنُ", "El-Mü'min", "Güven veren, emniyet bahşeden"),
    ("الْمُهَيْمِنُ", "El-Müheymin", "Her şeyi gözetip koruyan"),
    ("الْعَزِيزُ", "El-Azîz", "İzzet sahibi, mağlup edilemeyen"),
    ("الْجَبَّارُ", "El-Cebbâr", "Dilediğini yaptıran, her şeye hükmeden"),
    ("الْمُتَكَبِّرُ", "El-Mütekebbir", "Büyüklükte eşi olmayan"),
    ("الْخَالِقُ", "El-Hâlık", "Yaratan"),
    ("الْبَارِئُ", "El-Bâri'", "Yoktan var eden, yarattıklarını uyumlu kılan"),
    ("الْمُصَوِّرُ", "El-Musavvir", "Her şeye şekil ve suret veren"),
    ("الْغَفَّارُ", "El-Gaffâr", "Günahları çok çok bağışlayan"),
    ("الْقَهَّارُ", "El-Kahhâr", "Her şeye galip gelen"),
    ("الْوَهَّابُ", "El-Vehhâb", "Karşılıksız çok ihsan eden"),
    ("الرَّزَّاقُ", "Er-Rezzâk", "Rızık veren"),
    ("الْفَتَّاحُ", "El-Fettâh", "Hayır ve rahmet kapılarını açan"),
    ("الْعَلِيمُ", "El-Alîm", "Her şeyi bilen"),
    ("الْقَابِضُ", "El-Kâbıd", "Dilediğine rızkı daraltan, tutan"),
    ("الْبَاسِطُ", "El-Bâsıt", "Dilediğine rızkı genişleten"),
    ("الْخَافِضُ", "El-Hâfıd", "Alçaltan"),
    ("الرَّافِعُ", "Er-Râfi'", "Yükselten"),
    ("الْمُعِزُّ", "El-Mu'izz", "İzzet veren"),
    ("الْمُذِلُّ", "El-Müzill", "Zillete düşüren"),
    ("السَّمِيعُ", "Es-Semî'", "Her şeyi işiten"),
    ("الْبَصِيرُ", "El-Basîr", "Her şeyi gören"),
    ("الْحَكَمُ", "El-Hakem", "Hüküm veren, hakkı yerine getiren"),
    ("الْعَدْلُ", "El-Adl", "Mutlak adalet sahibi"),
    ("اللَّطِيفُ", "El-Latîf", "Lütuf sahibi, en ince işleri bilen"),
    ("الْخَبِيرُ", "El-Habîr", "Her şeyden haberdar"),
    ("الْحَلِيمُ", "El-Halîm", "Cezada acele etmeyen, yumuşak davranan"),
    ("الْعَظِيمُ", "El-Azîm", "Pek yüce, azamet sahibi"),
    ("الْغَفُورُ", "El-Gafûr", "Çok bağışlayan"),
    ("الشَّكُورُ", "Eş-Şekûr", "Az amele çok karşılık veren"),
    ("الْعَلِيُّ", "El-Aliyy", "Yüceler yücesi"),
    ("الْكَبِيرُ", "El-Kebîr", "Büyüklükte sonsuz olan"),
    ("الْحَفِيظُ", "El-Hafîz", "Koruyan, gözeten"),
    ("الْمُقِيتُ", "El-Mukît", "Her yaratığın rızkını veren, her şeye gücü yeten"),
    ("الْحَسِيبُ", "El-Hasîb", "Kulların hesabını gören, kullarına yeten"),
    ("الْجَلِيلُ", "El-Celîl", "Celal ve azamet sahibi"),
    ("الْكَرِيمُ", "El-Kerîm", "Çok cömert, kerem sahibi"),
    ("الرَّقِيبُ", "Er-Rakîb", "Her şeyi gözeten"),
    ("الْمُجِيبُ", "El-Mucîb", "Dualara karşılık veren"),
    ("الْوَاسِعُ", "El-Vâsi'", "İlmi ve rahmeti geniş olan"),
    ("الْحَكِيمُ", "El-Hakîm", "Her işi hikmetle yapan"),
    ("الْوَدُودُ", "El-Vedûd", "Kullarını seven, sevilmeye layık olan"),
    ("الْمَجِيدُ", "El-Mecîd", "Şanı yüce, ikramı bol"),
    ("الْبَاعِثُ", "El-Bâis", "Ölüleri dirilten"),
    ("الشَّهِيدُ", "Eş-Şehîd", "Her şeye şahit olan"),
    ("الْحَقُّ", "El-Hak", "Varlığı gerçek ve değişmez olan"),
    ("الْوَكِيلُ", "El-Vekîl", "Kendisine güvenilen, işleri üstlenen"),
    ("الْقَوِيُّ", "El-Kaviyy", "Kudret sahibi"),
    ("الْمَتِينُ", "El-Metîn", "Çok sağlam, çok güçlü"),
    ("الْوَلِيُّ", "El-Veliyy", "Müminlerin dostu ve yardımcısı"),
    ("الْحَمِيدُ", "El-Hamîd", "Övülmeye layık olan"),
    ("الْمُحْصِي", "El-Muhsî", "Her şeyi sayan, ilmiyle kuşatan"),
    ("الْمُبْدِئُ", "El-Mübdi'", "Her şeyi örneksiz yaratan"),
    ("الْمُعِيدُ", "El-Mu'îd", "Yarattıklarını yeniden yaratan"),
    ("الْمُحْيِي", "El-Muhyî", "Hayat veren"),
    ("الْمُمِيتُ", "El-Mümît", "Öldüren"),
    ("الْحَيُّ", "El-Hayy", "Ezelî ve ebedî hayat sahibi"),
    ("الْقَيُّومُ", "El-Kayyûm", "Her şeyi ayakta tutan"),
    ("الْوَاجِدُ", "El-Vâcid", "İstediğini bulan, hiçbir şeye muhtaç olmayan"),
    ("الْمَاجِدُ", "El-Mâcid", "Şanı büyük, şerefi yüce"),
    ("الْوَاحِدُ", "El-Vâhid", "Zatında ve sıfatlarında bir olan"),
    ("الصَّمَدُ", "Es-Samed", "Hiçbir şeye muhtaç olmayan, herkesin kendisine muhtaç olduğu"),
    ("الْقَادِرُ", "El-Kâdir", "Her şeye gücü yeten"),
    ("الْمُقْتَدِرُ", "El-Muktedir", "Kudretini diledikçe kullanan"),
    ("الْمُقَدِّمُ", "El-Mukaddim", "Dilediğini öne alan"),
    ("الْمُؤَخِّرُ", "El-Muahhir", "Dilediğini geriye bırakan"),
    ("الْأَوَّلُ", "El-Evvel", "Başlangıcı olmayan"),
    ("الْآخِرُ", "El-Âhir", "Sonu olmayan"),
    ("الظَّاهِرُ", "Ez-Zâhir", "Varlığı apaçık olan"),
    ("الْبَاطِنُ", "El-Bâtın", "Zatının mahiyeti kavranamayan"),
    ("الْوَالِي", "El-Vâlî", "Bütün kâinatı idare eden"),
    ("الْمُتَعَالِي", "El-Müteâlî", "Pek yüce, her şeyden üstün"),
    ("الْبَرُّ", "El-Berr", "İyilik ve ihsanı bol"),
    ("التَّوَّابُ", "Et-Tevvâb", "Tövbeleri kabul eden"),
    ("الْمُنْتَقِمُ", "El-Müntakım", "Zalimleri cezalandıran"),
    ("الْعَفُوُّ", "El-Afüvv", "Affı çok olan"),
    ("الرَّءُوفُ", "Er-Raûf", "Çok şefkatli"),
    ("مَالِكُ الْمُلْكِ", "Mâlikü'l-Mülk", "Mülkün sahibi"),
    ("ذُو الْجَلَالِ وَالْإِكْرَامِ", "Zü'l-Celâli ve'l-İkrâm", "Celal ve ikram sahibi"),
    ("الْمُقْسِطُ", "El-Muksit", "Adaletle hükmeden"),
    ("الْجَامِعُ", "El-Câmi'", "Dilediğini bir araya getiren"),
    ("الْغَنِيُّ", "El-Ganiyy", "Hiçbir şeye ihtiyacı olmayan, zengin olan"),
    ("الْمُغْنِي", "El-Mugnî", "Dilediğini zengin eden"),
    ("الْمَانِعُ", "El-Mâni'", "Dilediğini engelleyen, koruyan"),
    ("الضَّارُّ", "Ed-Dârr", "Hikmetiyle zarar veren"),
    ("النَّافِعُ", "En-Nâfi'", "Fayda veren"),
    ("النُّورُ", "En-Nûr", "Kâinatı aydınlatan, hidayet nuru veren"),
    ("الْهَادِي", "El-Hâdî", "Hidayet veren, doğru yolu gösteren"),
    ("الْبَدِيعُ", "El-Bedî'", "Eşsiz yaratan"),
    ("الْبَاقِي", "El-Bâkî", "Varlığı sonsuz olan"),
    ("الْوَارِثُ", "El-Vâris", "Her şeyin asıl sahibi"),
    ("الرَّشِيدُ", "Er-Reşîd", "Doğru yolu gösteren"),
    ("الصَّبُورُ", "Es-Sabûr", "Çok sabırlı"),
]


# ======================================================================
# data/ibadet.py
# ======================================================================
# Zikir, dua ve umre içerikleri. (Arapça, okunuş, anlam)

# ---------- Zikirler ----------
ZIKIRLER = [
    ("Sübhânallah", "سُبْحَانَ اللَّهِ", "Sübhânallah", "Allah her türlü eksiklikten uzaktır.", 33),
    ("Elhamdülillah", "الْحَمْدُ لِلَّهِ", "Elhamdülillâh", "Hamd Allah'a mahsustur.", 33),
    ("Allahu Ekber", "اللَّهُ أَكْبَرُ", "Allâhu Ekber", "Allah en büyüktür.", 33),
    ("Lâ ilâhe illallah", "لَا إِلَٰهَ إِلَّا اللَّهُ", "Lâ ilâhe illallâh", "Allah'tan başka ilah yoktur.", 100),
    ("Estağfirullah", "أَسْتَغْفِرُ اللَّهَ", "Estağfirullâh", "Allah'tan bağışlanma dilerim.", 100),
    ("Salavat", "اللَّهُمَّ صَلِّ عَلَىٰ سَيِّدِنَا مُحَمَّدٍ", "Allâhümme salli alâ seyyidinâ Muhammed", "Allah'ım, efendimiz Muhammed'e salât eyle.", 100),
    ("Lâ havle", "لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ", "Lâ havle ve lâ kuvvete illâ billâh", "Güç ve kuvvet ancak Allah'ladır.", 100),
    ("Hasbünallah", "حَسْبُنَا اللَّهُ وَنِعْمَ الْوَكِيلُ", "Hasbünallâhü ve ni'mel vekîl", "Allah bize yeter, O ne güzel vekildir.", 100),
    ("Sübhânallahi ve bihamdih", "سُبْحَانَ اللَّهِ وَبِحَمْدِهِ سُبْحَانَ اللَّهِ الْعَظِيمِ", "Sübhânallâhi ve bihamdihî, sübhânallâhil azîm", "Allah'ı hamd ile tesbih ederim; yüce Allah eksikliklerden uzaktır.", 100),
    ("Yûnus duası (Lâ ilâhe illâ ente)", "لَا إِلَٰهَ إِلَّا أَنْتَ سُبْحَانَكَ إِنِّي كُنْتُ مِنَ الظَّالِمِينَ", "Lâ ilâhe illâ ente sübhâneke innî kuntü minez-zâlimîn", "Senden başka ilah yoktur, seni tenzih ederim; ben zalimlerden oldum. (Enbiyâ, 87)", 100),
    ("Sübhânallahi ve bihamdihî", "سُبْحَانَ اللَّهِ وَبِحَمْدِهِ", "Sübhânallâhi ve bihamdihî", "Allah'ı hamd ile tenzih ederim. Günde 100 defa okuyanın hataları bağışlanır.", 100),
    ("Sübhânallahil azîm", "سُبْحَانَ اللَّهِ الْعَظِيمِ", "Sübhânallâhil azîm", "Yüce Allah'ı her eksiklikten tenzih ederim.", 100),
    ("Lâ ilâhe illallahü vahdehû", "لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَىٰ كُلِّ شَيْءٍ قَدِيرٌ", "Lâ ilâhe illallâhü vahdehû lâ şerîke leh, lehül-mülkü ve lehül-hamdü ve hüve alâ külli şey'in kadîr", "Allah'tan başka ilah yoktur; tektir, ortağı yoktur. Mülk ve hamd O'nundur, O her şeye kadirdir.", 100),
    ("Estağfirullâhel azîm", "أَسْتَغْفِرُ اللَّهَ الْعَظِيمَ وَأَتُوبُ إِلَيْهِ", "Estağfirullâhel azîm ve etûbü ileyh", "Yüce Allah'tan bağışlanma diler, O'na tevbe ederim.", 100),
    ("Seyyidül istiğfar", "اللَّهُمَّ أَنْتَ رَبِّي لَا إِلَٰهَ إِلَّا أَنْتَ خَلَقْتَنِي وَأَنَا عَبْدُكَ", "Allâhümme ente rabbî lâ ilâhe illâ ente halaktenî ve ene abdük", "Allah'ım! Sen benim Rabbimsin, senden başka ilah yoktur. Beni sen yarattın, ben senin kulunum. (Seyyidül istiğfarın başı)", 33),
    ("Salât-ı Ibrâhîmiyye", "اللَّهُمَّ صَلِّ عَلَىٰ مُحَمَّدٍ وَعَلَىٰ آلِ مُحَمَّدٍ كَمَا صَلَّيْتَ عَلَىٰ إِبْرَاهِيمَ", "Allâhümme salli alâ Muhammedin ve alâ âli Muhammed, kemâ salleyte alâ İbrâhîme ve alâ âli İbrâhîm", "Allah'ım! İbrâhîm'e ve ailesine salât ettiğin gibi Muhammed'e ve ailesine de salât et.", 100),
    ("Hasbiyallâhü lâ ilâhe illâ hû", "حَسْبِيَ اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ عَلَيْهِ تَوَكَّلْتُ وَهُوَ رَبُّ الْعَرْشِ الْعَظِيمِ", "Hasbiyallâhü lâ ilâhe illâ hû, aleyhi tevekkeltü ve hüve rabbül-arşil-azîm", "Bana Allah yeter, O'ndan başka ilah yoktur. O'na dayandım, O yüce arşın Rabbidir. (Tevbe, 129)", 7),
    ("Rabbenâ âtinâ", "رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ", "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr", "Rabbimiz! Bize dünyada da âhirette de iyilik ver, bizi ateş azabından koru. (Bakara, 201)", 33),
    ("Rabbi zidnî ilmâ", "رَبِّ زِدْنِي عِلْمًا", "Rabbi zidnî ılmâ", "Rabbim! İlmimi artır. (Tâhâ, 114)", 33),
    ("Yâ Hayyü yâ Kayyûm", "يَا حَيُّ يَا قَيُّومُ بِرَحْمَتِكَ أَسْتَغِيثُ", "Yâ Hayyü yâ Kayyûm, bi-rahmetike estegîs", "Ey diri, ey her şeyi ayakta tutan! Rahmetinle yardım dilerim.", 100),
    ("Yâ Rahmân yâ Rahîm", "يَا رَحْمَنُ يَا رَحِيمُ", "Yâ Rahmân yâ Rahîm", "Ey Rahmân, ey Rahîm! (Allah'ın rahmet isimleri)", 100),
    ("Afv duası (Allâhümme inneke afüvvün)", "اللَّهُمَّ إِنَّكَ عَفُوٌّ تُحِبُّ الْعَفْوَ فَاعْفُ عَنِّي", "Allâhümme inneke afüvvün tühıbbül-afve fa'fü annî", "Allah'ım! Sen affedicisin, affı seversin; beni affet.", 33),
    ("Allâhümme eînnî alâ zikrik", "اللَّهُمَّ أَعِنِّي عَلَىٰ ذِكْرِكَ وَشُكْرِكَ وَحُسْنِ عِبَادَتِكَ", "Allâhümme eînnî alâ zikrike ve şükrike ve hüsni ibâdetik", "Allah'ım! Seni anmamda, sana şükretmemde ve güzel ibadet etmemde bana yardım et.", 33),
    ("Bismillâhillezî lâ yedurru", "بِسْمِ اللَّهِ الَّذِي لَا يَضُرُّ مَعَ اسْمِهِ شَيْءٌ فِي الْأَرْضِ وَلَا فِي السَّمَاءِ وَهُوَ السَّمِيعُ الْعَلِيمُ", "Bismillâhillezî lâ yedurru mea ismihî şey'ün fil-ardı ve lâ fis-semâ'i ve hüves-semîul-alîm", "Adıyla birlikte yerde ve gökte hiçbir şeyin zarar veremediği Allah'ın adıyla. O işitir ve bilir. (Sabah akşam 3 defa)", 3),
    ("Ya Allah", "يَا اللَّهُ", "Yâ Allah", "Ey Allah!", 100),
    ("Lâ ilâhe illallâh Muhammedün Resûlullâh", "لَا إِلَٰهَ إِلَّا اللَّهُ مُحَمَّدٌ رَسُولُ اللَّهِ", "Lâ ilâhe illallâh, Muhammedün Resûlullâh", "Allah'tan başka ilah yoktur, Muhammed Allah'ın elçisidir. (Kelime-i tevhid)", 100),
    ("Âmentü", "آمَنْتُ بِاللَّهِ وَمَلَائِكَتِهِ وَكُتُبِهِ وَرُسُلِهِ وَالْيَوْمِ الْآخِرِ وَالْقَدَرِ خَيْرِهِ وَشَرِّهِ مِنَ اللَّهِ تَعَالَىٰ وَالْبَعْثِ بَعْدَ الْمَوْتِ", "Âmentü billâhi ve melâiketihî ve kütübihî ve rusülihî vel-yevmil-âhiri ve bil-kaderi hayrihî ve şerrihî minallâhi teâlâ vel-ba'sü ba'del-mevt", "Allah'a, meleklerine, kitaplarına, peygamberlerine, âhiret gününe, kaderin hayrının ve şerrinin Allah'tan olduğuna ve ölümden sonra dirilmeye inandım.", 7),
    ("İhlâs Sûresi", "قُلْ هُوَ اللَّهُ أَحَدٌ", "Kul hüvallâhü ehad", "De ki: O, Allah'tır, bir tektir. (İhlâs, 1)", 11),
    ("Lâ ilâhe illallâh (500)", "لَا إِلَٰهَ إِلَّا اللَّهُ", "Lâ ilâhe illallâh", "Allah'tan başka ilah yoktur. En faziletli zikirlerdendir.", 500),
    ("Allâhümme salli (kısa salavat)", "صَلَّى اللَّهُ عَلَيْهِ وَسَلَّمَ", "Sallallâhü aleyhi ve sellem", "Allah ona salât ve selam etsin.", 100),
    ("Hasbünallâh (Âl-i İmrân 173)", "حَسْبُنَا اللَّهُ وَنِعْمَ الْوَكِيلُ نِعْمَ الْمَوْلَىٰ وَنِعْمَ النَّصِيرُ", "Hasbünallâhü ve ni'mel-vekîl, ni'mel-mevlâ ve ni'men-nasîr", "Allah bize yeter, O ne güzel vekil, ne güzel dost ve ne güzel yardımcıdır.", 100),
    ("Rabbiğfir lî ve tüb aleyye", "رَبِّ اغْفِرْ لِي وَتُبْ عَلَيَّ إِنَّكَ أَنْتَ التَّوَّابُ الرَّحِيمُ", "Rabbiğfir lî ve tüb aleyye inneke entet-tevvâbür-rahîm", "Rabbim! Beni bağışla, tevbemi kabul et. Sen tevbeleri çok kabul eden, çok merhametlisin. (Hadiste bir mecliste 100 defa söylendiği bildirilir.)", 100),
    ("Estağfirullâhellezî lâ ilâhe illâ hüvel hayyel kayyûm", "أَسْتَغْفِرُ اللَّهَ الَّذِي لَا إِلَٰهَ إِلَّا هُوَ الْحَيَّ الْقَيُّومَ وَأَتُوبُ إِلَيْهِ", "Estağfirullâhellezî lâ ilâhe illâ hüvel hayyel kayyûme ve etûbü ileyh", "Kendisinden başka ilah olmayan, diri ve her şeyi ayakta tutan Allah'tan bağışlanma diler, O'na tevbe ederim.", 33),
    ("Rabbenâ zalemnâ enfüsenâ", "رَبَّنَا ظَلَمْنَا أَنْفُسَنَا وَإِنْ لَمْ تَغْفِرْ لَنَا وَتَرْحَمْنَا لَنَكُونَنَّ مِنَ الْخَاسِرِينَ", "Rabbenâ zalemnâ enfüsenâ ve in lem tağfir lenâ ve terhamnâ le nekûnenne minel hâsirîn", "Rabbimiz! Kendimize zulmettik. Bizi bağışlamaz ve bize merhamet etmezsen mutlaka ziyana uğrayanlardan oluruz. (A'râf, 23)", 33),
    ("Rabbenâğfir lî ve li-vâlideyye", "رَبَّنَا اغْفِرْ لِي وَلِوَالِدَيَّ وَلِلْمُؤْمِنِينَ يَوْمَ يَقُومُ الْحِسَابُ", "Rabbenâğfir lî ve li-vâlideyye ve lil-mü'minîne yevme yekûmül hisâb", "Rabbimiz! Hesap gününde beni, annemi babamı ve bütün müminleri bağışla. (İbrâhîm, 41)", 33),
    ("Yâ Rezzâk", "يَا رَزَّاقُ", "Yâ Rezzâk", "Ey rızık veren! (Allah'ın rızık veren ismi)", 100),
    ("Yâ Fettâh", "يَا فَتَّاحُ", "Yâ Fettâh", "Ey her türlü kapıyı açan! (Allah'ın isimlerinden)", 100),
    ("Allâhümmekfinî bi helâlik", "اللَّهُمَّ اكْفِنِي بِحَلَالِكَ عَنْ حَرَامِكَ وَأَغْنِنِي بِفَضْلِكَ عَمَّنْ سِوَاكَ", "Allâhümmekfinî bi helâlike an harâmik, ve ağninî bi fadlike amman sivâk", "Allah'ım! Helalinle beni haramından müstağni kıl, lütfunla beni senden başkasına muhtaç etme. (Tirmizî)", 33),
    ("Rızık, ilim ve amel duası", "اللَّهُمَّ إِنِّي أَسْأَلُكَ رِزْقًا طَيِّبًا وَعِلْمًا نَافِعًا وَعَمَلًا مُتَقَبَّلًا", "Allâhümme innî es'elüke rızkan tayyiben ve ilmen nâfi'an ve amelen mütekabbelâ", "Allah'ım! Senden helal rızık, faydalı ilim ve kabul edilen amel isterim. (İbn Mâce, sabah okunur)", 11),
    ("Rabbi innî limâ enzelte", "رَبِّ إِنِّي لِمَا أَنْزَلْتَ إِلَيَّ مِنْ خَيْرٍ فَقِيرٌ", "Rabbi innî limâ enzelte ileyye min hayrin fakîr", "Rabbim! Bana indireceğin her hayra muhtacım. (Kasas, 24)", 33),
    ("Hüdâ, takvâ, iffet ve gınâ duası", "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْهُدَىٰ وَالتُّقَىٰ وَالْعَفَافَ وَالْغِنَىٰ", "Allâhümme innî es'elüke'l-hüdâ vet-tukâ vel-afâfe vel-ğınâ", "Allah'ım! Senden hidayet, takvâ, iffet ve gönül zenginliği isterim. (Müslim)", 33),
    ("Yâ Şâfî", "يَا شَافِي", "Yâ Şâfî", "Ey şifa veren! (Allah'ın isimlerinden)", 100),
    ("Şifa duası (Allâhümme rabben-nâs)", "اللَّهُمَّ رَبَّ النَّاسِ أَذْهِبِ الْبَأْسَ اشْفِ أَنْتَ الشَّافِي لَا شِفَاءَ إِلَّا شِفَاؤُكَ شِفَاءً لَا يُغَادِرُ سَقَمًا", "Allâhümme rabben-nâs, ezhibil be's, işfi entel Şâfî lâ şifâe illâ şifâük, şifâen lâ yüğâdirü sekamâ", "Ey insanların Rabbi Allah'ım! Sıkıntıyı gider, şifa ver. Şifa veren sensin; senin şifandan başka şifa yoktur, hastalık bırakmayan bir şifa ver. (Buhârî, Müslim)", 7),
    ("Eyyûb duası", "رَبِّي أَنِّي مَسَّنِيَ الضُّرُّ وَأَنْتَ أَرْحَمُ الرَّاحِمِينَ", "Rabbî ennî messeniyed-durru ve ente erhamür-râhimîn", "Rabbim! Bana zarar dokundu, sen merhametlilerin en merhametlisisin. (Enbiyâ, 83)", 33),
    ("Ağrı için dua", "أَعُوذُ بِعِزَّةِ اللَّهِ وَقُدْرَتِهِ مِنْ شَرِّ مَا أَجِدُ وَأُحَاذِرُ", "Eûzü bi izzetillâhi ve kudretihî min şerri mâ ecidü ve uhâzir", "Hissettiğim ve çekindiğim şeyin şerrinden Allah'ın izzetine ve kudretine sığınırım. (Müslim; ağrıyan yere elle 7 defa)", 7),
    ("Kerb duası (Lâ ilâhe illallâhül azîmül halîm)", "لَا إِلَٰهَ إِلَّا اللَّهُ الْعَظِيمُ الْحَلِيمُ لَا إِلَٰهَ إِلَّا اللَّهُ رَبُّ الْعَرْشِ الْعَظِيمِ لَا إِلَٰهَ إِلَّا اللَّهُ رَبُّ السَّمَاوَاتِ وَرَبُّ الْأَرْضِ وَرَبُّ الْعَرْشِ الْكَرِيمِ", "Lâ ilâhe illallâhül azîmül halîm, lâ ilâhe illallâhü rabbül arşil azîm, lâ ilâhe illallâhü rabbüs-semâvâti ve rabbül ardı ve rabbül arşil kerîm", "Yüce ve halîm olan Allah'tan başka ilah yoktur. Yüce arşın Rabbi Allah'tan başka ilah yoktur. Göklerin, yerin ve kerim arşın Rabbi Allah'tan başka ilah yoktur. (Buhârî, Müslim; sıkıntı duası)", 7),
    ("Allâhümme rahmeteke ercû", "اللَّهُمَّ رَحْمَتَكَ أَرْجُو فَلَا تَكِلْنِي إِلَىٰ نَفْسِي طَرْفَةَ عَيْنٍ وَأَصْلِحْ لِي شَأْنِي كُلَّهُ لَا إِلَٰهَ إِلَّا أَنْتَ", "Allâhümme rahmeteke ercû fe lâ tekilnî ilâ nefsî tarfete aynin ve aslih lî şe'nî küllehû lâ ilâhe illâ ent", "Allah'ım! Rahmetini umarım. Beni göz açıp kapayıncaya kadar bile kendi başıma bırakma, bütün işimi düzelt. Senden başka ilah yoktur. (Ebû Dâvûd)", 33),
    ("Hemm ve hüzün duası", "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ وَالْعَجْزِ وَالْكَسَلِ", "Allâhümme innî eûzü bike minel hemmi vel hazeni vel aczi vel keselî", "Allah'ım! Tasadan, üzüntüden, acizlikten ve tembellikten sana sığınırım. (Buhârî)", 11),
    ("Yâ Selâm", "يَا سَلَامُ", "Yâ Selâm", "Ey selamet veren, her eksiklikten uzak olan! (Allah'ın isimlerinden)", 100),
    ("Eûzü kelimâtillâhit-tâmmât", "أَعُوذُ بِكَلِمَاتِ اللَّهِ التَّامَّاتِ مِنْ شَرِّ مَا خَلَقَ", "Eûzü bi kelimâtillâhit-tâmmâti min şerri mâ halak", "Yarattığı şeylerin şerrinden Allah'ın eksiksiz kelimelerine sığınırım. (Müslim)", 3),
    ("Eûzü billâhi mineş-şeytânir racîm", "أَعُوذُ بِاللَّهِ مِنَ الشَّيْطَانِ الرَّجِيمِ", "Eûzü billâhi mineş-şeytânir-racîm", "Kovulmuş şeytandan Allah'a sığınırım.", 33),
    ("Felak Sûresi", "قُلْ أَعُوذُ بِرَبِّ الْفَلَقِ مِنْ شَرِّ مَا خَلَقَ", "Kul eûzü bi rabbil felak, min şerri mâ halak", "De ki: Yarattığı şeylerin şerrinden sabahın Rabbine sığınırım. (Felak, 1-2)", 3),
    ("Nâs Sûresi", "قُلْ أَعُوذُ بِرَبِّ النَّاسِ مَلِكِ النَّاسِ إِلَٰهِ النَّاسِ", "Kul eûzü bi rabbin-nâs, melikin-nâs, ilâhin-nâs", "De ki: İnsanların Rabbine, insanların melikine, insanların ilahına sığınırım. (Nâs, 1-3)", 3),
    ("Şükür duası (Allâhümme mâ asbaha bî)", "اللَّهُمَّ مَا أَصْبَحَ بِي مِنْ نِعْمَةٍ أَوْ بِأَحَدٍ مِنْ خَلْقِكَ فَمِنْكَ وَحْدَكَ لَا شَرِيكَ لَكَ فَلَكَ الْحَمْدُ وَلَكَ الشُّكْرُ", "Allâhümme mâ asbaha bî min ni'metin ev bi ehadin min halkıke fe minke vahdeke lâ şerîke leke, fe lekel hamdü ve lekeş-şükr", "Allah'ım! Bende ya da yarattıklarından birinde sabaha çıkan her nimet yalnız sendendir, ortağın yoktur. Hamd de şükür de sanadır. (Ebû Dâvûd)", 3),
    ("Elhamdülillâhi alâ külli hâl", "الْحَمْدُ لِلَّهِ عَلَىٰ كُلِّ حَالٍ", "Elhamdülillâhi alâ külli hâl", "Her hâlde hamd Allah'adır.", 100),
    ("Elhamdülillâhi rabbil âlemîn", "الْحَمْدُ لِلَّهِ رَبِّ الْعَالَمِينَ", "Elhamdülillâhi rabbil âlemîn", "Hamd, âlemlerin Rabbi Allah'a mahsustur. (Fâtiha, 2)", 100),
    ("Rabbişrah lî sadrî", "رَبِّ اشْرَحْ لِي صَدْرِي وَيَسِّرْ لِي أَمْرِي", "Rabbişrah lî sadrî ve yessir lî emrî", "Rabbim! Göğsümü genişlet, işimi kolaylaştır. (Tâhâ, 25-26)", 33),
    ("Rabbenâ lâ tüziğ kulûbenâ", "رَبَّنَا لَا تُزِغْ قُلُوبَنَا بَعْدَ إِذْ هَدَيْتَنَا وَهَبْ لَنَا مِنْ لَدُنْكَ رَحْمَةً إِنَّكَ أَنْتَ الْوَهَّابُ", "Rabbenâ lâ tüziğ kulûbenâ ba'de iz hedeytenâ ve heb lenâ min ledünke rahmeh, inneke entel Vehhâb", "Rabbimiz! Bizi doğru yola ilettikten sonra kalplerimizi kaydırma, bize katından rahmet ver. Sen çok bağışlayansın. (Âl-i İmrân, 8)", 33),
    ("Yâ Kalbe'l-mukallibe", "يَا مُقَلِّبَ الْقُلُوبِ ثَبِّتْ قَلْبِي عَلَىٰ دِينِكَ", "Yâ mukallibel kulûb, sebbit kalbî alâ dînik", "Ey kalpleri çeviren! Kalbimi dininde sabit kıl. (Tirmizî)", 33),
    ("Furkân 74 (aile duası)", "رَبَّنَا هَبْ لَنَا مِنْ أَزْوَاجِنَا وَذُرِّيَّاتِنَا قُرَّةَ أَعْيُنٍ وَاجْعَلْنَا لِلْمُتَّقِينَ إِمَامًا", "Rabbenâ heb lenâ min ezvâcinâ ve zürriyyâtinâ kurrate a'yunin vec'alnâ lil müttekîne imâmâ", "Rabbimiz! Bize eşlerimizden ve çocuklarımızdan göz aydınlığı ver, bizi takvâ sahiplerine önder kıl. (Furkân, 74)", 33),
    ("Hayırlı evlat duası", "رَبِّ هَبْ لِي مِنْ لَدُنْكَ ذُرِّيَّةً طَيِّبَةً إِنَّكَ سَمِيعُ الدُّعَاءِ", "Rabbi heb lî min ledünke zürriyyeten tayyibeh, inneke semî'ud-duâ", "Rabbim! Bana katından hayırlı bir nesil ver. Sen duayı işitensin. (Âl-i İmrân, 38)", 33),
    ("Anne baba için dua", "رَبِّ ارْحَمْهُمَا كَمَا رَبَّيَانِي صَغِيرًا", "Rabbirhamhümâ kemâ rabbeyânî sağîrâ", "Rabbim! Onlar beni küçükken terbiye ettikleri gibi sen de onlara merhamet et. (İsrâ, 24)", 33),
    ("Hacet duası (Lâ ilâhe illallâhül halîmül kerîm)", "لَا إِلَٰهَ إِلَّا اللَّهُ الْحَلِيمُ الْكَرِيمُ سُبْحَانَ اللَّهِ رَبِّ الْعَرْشِ الْعَظِيمِ الْحَمْدُ لِلَّهِ رَبِّ الْعَالَمِينَ", "Lâ ilâhe illallâhül halîmül kerîm, sübhânallâhi rabbil arşil azîm, elhamdülillâhi rabbil âlemîn", "Halîm ve kerîm olan Allah'tan başka ilah yoktur. Yüce arşın Rabbi Allah'ı tenzih ederim. Hamd âlemlerin Rabbi Allah'a mahsustur. (Tirmizî, İbn Mâce)", 11),
    ("Hüsn-i hâtime duası", "اللَّهُمَّ أَحْسِنْ عَاقِبَتَنَا فِي الْأُمُورِ كُلِّهَا وَأَجِرْنَا مِنْ خِزْيِ الدُّنْيَا وَعَذَابِ الْآخِرَةِ", "Allâhümme ahsin âkıbetenâ fil ümûri küllihâ ve ecirnâ min hızyid-dünyâ ve azâbil âhira", "Allah'ım! Bütün işlerimizin sonunu güzel kıl, bizi dünya rezilliğinden ve âhiret azabından koru.", 33),
    ("Kelime-i şehâdet", "أَشْهَدُ أَنْ لَا إِلَٰهَ إِلَّا اللَّهُ وَأَشْهَدُ أَنَّ مُحَمَّدًا عَبْدُهُ وَرَسُولُهُ", "Eşhedü en lâ ilâhe illallâh ve eşhedü enne Muhammeden abdühû ve resûlüh", "Allah'tan başka ilah olmadığına ve Muhammed'in O'nun kulu ve elçisi olduğuna şahitlik ederim.", 33),
]

# Zikir temaları (niyete göre): (başlık, simge, renk, zikir adları). Bir zikir birden çok temada olabilir.
# Zikir ayrıntıları: ad -> (kaynak / açıklama, ne zaman okunur, düşünmek için)
ZIKIR_BILGI = {
    "Sübhânallah": ("Tesbihin temel ifadesidir. Namazdan sonraki tesbihatta 33 kez okunur.", "Namazlardan sonra, yürürken, beklerken, gün içinde fırsat buldukça.", "Allah'ı her eksiklikten uzak tutmayı ve yarattıklarındaki düzeni düşün."),
    "Elhamdülillah": ("Hamd ve şükür ifadesidir. Namazdan sonraki tesbihatta 33 kez okunur.", "Namazlardan sonra, bir nimet gördüğünde, günün başında ve sonunda.", "Sahip olduğun nimetleri tek tek hatırla."),
    "Allahu Ekber": ("Tekbirdir. Ezanda, namazda ve namaz sonrası tesbihatta geçer.", "Namazlardan sonra, bayramlarda, zorluk karşısında.", "Allah'ın her şeyden büyük olduğunu hatırla, kaygılarını O'na bırak."),
    "Lâ ilâhe illallah": ("Tevhid cümlesidir, imanın temelini ifade eder.", "Her zaman. Özellikle sabah, akşam ve sıkıntıda.", "Kalbinde Allah'tan başka hiçbir şeye ilâh gibi bağlanmadığına niyet et."),
    "Estağfirullah": ("Allah'tan bağışlanma dilemektir.", "Namazlardan sonra, günün sonunda, hata yaptığını fark ettiğinde, seher vaktinde.", "Pişmanlıkla oku ve aynı hataya dönmemeye niyet et."),
    "Salavat": ("Peygamberimize salât ve selâm getirmektir. Ahzâb sûresi 56. ayetteki emre uyar.", "Cuma günü, dua öncesi ve sonrası, adı anıldığında.", "Onun örnek ahlâkını ve sünnetini düşün."),
    "Lâ havle": ("Hadislerde cennet hazinelerinden bir hazine olarak anılır.", "Zorlandığında, bir işe başlarken, gücünün yetmediği yerde.", "Güç ve kuvvetin yalnız Allah'tan olduğunu hatırla."),
    "Hasbünallah": ("Allah bize yeter anlamında bir tevekkül zikridir.", "Endişe ve sıkıntıda, bir işe girişirken.", "Elinden geleni yaptıktan sonra sonucu Allah'a bırak."),
    "Sübhânallahi ve bihamdih": ("Tesbih ile hamdi birleştirir. Hadislerde fazileti anlatılan zikirlerdendir.", "Sabah ve akşam, gün içinde.", "Hem eksiklikten uzak tutmayı hem şükrü birlikte düşün."),
    "Yûnus duası (Lâ ilâhe illâ ente)": ("Enbiyâ sûresi 87. ayette Hz. Yûnus'un balığın karnında yaptığı duadır.", "Darlık ve sıkıntı anında, hata sonrası tevbe ederken.", "Hz. Yûnus'un karanlıkta tevhid, tesbih ve itiraf ile Allah'a yönelişini düşün."),
    "Sübhânallahi ve bihamdihî": ("Tesbih ve hamdi birleştiren kısa bir zikirdir.", "Sabah-akşam ve gün içinde.", "Anlamını bilerek, acele etmeden tekrar et."),
    "Sübhânallahil azîm": ("Allah'ı büyüklüğüyle anarak her eksiklikten uzak tutmaktır. Rükûda da okunur.", "Namazda rükûda, namaz sonrası ve gün içinde.", "Allah'ın azametini ve kendi acizliğini düşün."),
    "Lâ ilâhe illallahü vahdehû": ("Tevhid ve hamd içeren, hadislerde namaz sonrası ve sabah-akşam zikri olarak geçen uzun bir zikirdir.", "Namazlardan sonra, sabah ve akşam.", "Mülkün, hamdin ve gücün Allah'a ait olduğunu düşün."),
    "Estağfirullâhel azîm": ("Büyük olan Allah'tan bağışlanma dilemektir.", "Namaz sonrası, gün sonunda, seher vaktinde.", "Dilini ve kalbini aynı pişmanlıkta buluştur."),
    "Seyyidül istiğfar": ("Hadis kaynaklarında istiğfarın en güzel biçimi olarak bildirilir.", "Sabah ve akşam. Anlamını bilerek okumak gerekir.", "Nimeti de kusuru da itiraf edip bağışlanmayı yalnız Allah'tan dile."),
    "Salât-ı Ibrâhîmiyye": ("Namazın son oturuşunda okunan salavattır.", "Namazların son oturuşunda ve dua öncesinde.", "Peygamberlerin ve ümmetin birliğini düşün."),
    "Hasbiyallâhü lâ ilâhe illâ hû": ("Tevbe sûresi 129. ayette geçen tevekkül ifadesidir.", "Sabah ve akşam, korku ve endişe anında.", "Yalnız Allah'a dayanmanın huzurunu hisset."),
    "Rabbenâ âtinâ": ("Bakara sûresi 201. ayette geçen, dünya ve âhiret iyiliği isteyen duadır.", "Namaz sonrası, tavaf ve her türlü duada.", "Dünya ve âhiret iyiliğini birlikte istemeyi düşün."),
    "Rabbi zidnî ilmâ": ("Tâhâ sûresi 114. ayette ilim artışı için öğretilen duadır.", "Ders çalışmadan önce, okumaya başlarken.", "İlmin amel ve edeple güzelleştiğini hatırla."),
    "Yâ Hayyü yâ Kayyûm": ("Allah'ın Hayy ve Kayyûm isimleriyle yapılan yakarıştır.", "Sıkıntıda ve dua ederken.", "Her şeyi ayakta tutanın Allah olduğunu düşün."),
    "Yâ Rahmân yâ Rahîm": ("Allah'ın rahmet isimleriyle yapılan yakarıştır.", "Her zaman, özellikle merhamet ve af dilerken.", "Rahmetinin her şeyi kuşattığını hatırla."),
    "Afv duası (Allâhümme inneke afüvvün)": ("Hz. Âişe'ye öğretildiği bildirilen, af isteyen duadır.", "Özellikle Kadir gecesi ve Ramazan'ın son günlerinde.", "Affı seven Allah'tan affını istemeyi düşün."),
    "Allâhümme eînnî alâ zikrik": ("Namazdan sonra okunması öğretilen, zikir, şükür ve güzel ibadet için yardım isteyen duadır.", "Namaz sonrası.", "İbadet gücünün Allah'ın yardımıyla olduğunu hatırla."),
    "Bismillâhillezî lâ yedurru": ("Sabah ve akşam okunması hadislerde bildirilen korunma zikridir.", "Sabah ve akşam, üçer kez.", "Zararın da yardımın da Allah'ın izniyle olduğunu düşün."),
    "Ya Allah": ("Allah lafzıyla yapılan en kısa yöneliş ve çağrıdır.", "Her zaman.", "Kalbini yalnız Allah'a çevirmeyi düşün."),
    "Lâ ilâhe illallâh Muhammedün Resûlullâh": ("Kelime-i tevhiddir. İslâm'ın temel sözüdür.", "Her zaman. Özellikle sabah-akşam.", "Allah'ı bir bilip Peygamber'in yolunu izlemeye niyet et."),
    "Âmentü": ("İslâm'ın iman esaslarını toplu olarak ifade eden metindir.", "Öğrenirken, namaz sonrası ve iman tazelemek isteyince.", "Altı esası tek tek düşünüp anlamını kavra."),
    "İhlâs Sûresi": ("Kur'an'ın 112. sûresidir. Allah'ın birliğini bildirir.", "Namazlarda, sabah-akşam ve yatmadan önce.", "Allah'ın doğurmadığını, doğmadığını ve dengi olmadığını düşün."),
    "Lâ ilâhe illallâh (500)": ("Tevhid zikrinin daha uzun çekilen hâlidir.", "Yoğun zikir için ayrılan vakitlerde.", "Sayıdan çok kalbin hazır olmasına dikkat et."),
    "Allâhümme salli (kısa salavat)": ("Peygamberimize kısa salavat getirmektir.", "Her zaman, özellikle cuma günü.", "Salavatın bir sevgi ve bağlılık ifadesi olduğunu düşün."),
    "Hasbünallâh (Âl-i İmrân 173)": ("Âl-i İmrân sûresi 173. ayette zorluk anında müminlerin söylediği sözdür.", "Korku ve sıkıntıda.", "Allah'ın en güzel vekil olduğunu hatırla."),
    "Rabbiğfir lî ve tüb aleyye": ("Bağışlanma ve tevbenin kabulü için okunan bir duadır.", "Namazlarda, gün sonunda.", "Tevbenin kapısının açık olduğunu düşün."),
    "Estağfirullâhellezî lâ ilâhe illâ hüvel hayyel kayyûm": ("Hadislerde bağışlanma için öğretilen uzun istiğfar biçimidir.", "Gün sonunda ve namaz sonrası.", "Hayy ve Kayyûm olan Allah'tan af dilemeyi düşün."),
    "Rabbenâ zalemnâ enfüsenâ": ("A'râf sûresi 23. ayette Hz. Âdem ve Havvâ'nın tevbe duasıdır.", "Hata sonrası, tevbe ederken.", "İlk insanların hatasını kabul edişini ve af dileyişini düşün."),
    "Rabbenâğfir lî ve li-vâlideyye": ("İbrâhîm sûresi 41. ayetteki dua.", "Namaz sonrası, anne babayı anarken.", "Anne babana şükranını ve borcunu hatırla."),
    "Yâ Rezzâk": ("Rızık veren anlamındaki Allah'ın ismiyle yapılan yakarıştır.", "Rızık ve bereket isterken.", "Rızkın sebeplere sarılıp Allah'a güvenmekle geldiğini hatırla."),
    "Yâ Fettâh": ("Her türlü kapıyı açan anlamındaki Allah'ın ismiyle yakarıştır.", "Kapalı görünen işlerde, iş başlarken.", "Zorlukların da O'nun izniyle açılacağını düşün."),
    "Allâhümmekfinî bi helâlik": ("Hadislerde borç ve rızık için öğretilen duadır.", "Rızık ve borç sıkıntısında.", "Helâlle yetinmeyi ve haramdan uzak durmayı düşün."),
    "Rızık, ilim ve amel duası": ("Sabah okunması hadislerde bildirilen faydalı ilim, helâl rızık ve kabul olunan amel duasıdır.", "Sabah namazından sonra.", "Günün niyetini ilim, helâl kazanç ve makbul amel olarak belirle."),
    "Rabbi innî limâ enzelte": ("Kasas sûresi 24. ayette Hz. Mûsâ'nın dua ettiği ifadedir.", "Rızık ve ihtiyaç duyduğunda.", "Hz. Mûsâ'nın ihtiyacını Allah'a arz edişini düşün."),
    "Hüdâ, takvâ, iffet ve gınâ duası": ("Hadislerde Peygamberimizin okuduğu bildirilen duadır.", "Sabah ve akşam, namaz sonrası.", "Doğru yolu, takvayı, iffeti ve gönül zenginliğini iste."),
    "Yâ Şâfî": ("Şifa veren anlamındaki Allah'ın ismiyle yakarıştır.", "Hastalıkta ve şifa dilerken.", "Tedaviye başvurmanın da tevekkülle çelişmediğini hatırla."),
    "Şifa duası (Allâhümme rabben-nâs)": ("Hastaya okunan, Peygamberimizden bildirilen şifa duasıdır.", "Hasta ziyaretinde ve hastalıkta.", "Şifanın yalnız Allah'tan olduğunu düşün."),
    "Eyyûb duası": ("Enbiyâ sûresi 83. ayette Hz. Eyyûb'un sıkıntıda yaptığı duadır.", "Hastalık ve sıkıntıda.", "Hz. Eyyûb'un sabrını düşün."),
    "Ağrı için dua": ("Hadiste ağrıyan yere elini koyup okunması bildirilen duadır.", "Ağrı duyulan yere elini koyarak.", "Sabırla dua edip tedaviyi ihmal etme."),
    "Kerb duası (Lâ ilâhe illallâhül azîmül halîm)": ("Hadislerde sıkıntı anı duası olarak bildirilir.", "Sıkıntı ve kaygı anlarında.", "Allah'ın yüceliğini ve hilmini düşünerek rahatla."),
    "Allâhümme rahmeteke ercû": ("Hadislerde sıkıntıdayken okunan, Allah'ın rahmetini uman duadır.", "Sıkıntı anlarında.", "Yalnız Allah'ın rahmetine sığındığını düşün."),
    "Hemm ve hüzün duası": ("Hadislerde keder ve üzüntü giderme duası olarak bildirilir.", "Üzüntü ve kaygıda.", "Üzüntülerini Allah'a arz et."),
    "Yâ Selâm": ("Esenlik veren anlamındaki Allah'ın ismiyle yakarıştır.", "Huzur isterken, korku ve gerginlikte.", "Gönlünün huzurunun Allah'ı anmakla bulunacağını hatırla."),
    "Eûzü kelimâtillâhit-tâmmât": ("Hadislerde korunma için bildirilen dua.", "Sabah, akşam ve yolculukta, bir yere inince.", "Her şeyin Allah'ın koruması altında olduğunu düşün."),
    "Eûzü billâhi mineş-şeytânir racîm": ("İstiâze, Allah'a sığınma ifadesidir. Kur'an okumadan önce söylenir.", "Kur'an okumadan önce, öfkelenince.", "Allah'ın korumasına sığınmanın değerini düşün."),
    "Felak Sûresi": ("Kur'an'ın 113. sûresidir. Sığınma sûresidir.", "Sabah-akşam, yatmadan önce.", "Her türlü kötülükten Allah'a sığınmayı düşün."),
    "Nâs Sûresi": ("Kur'an'ın 114. sûresidir. Sığınma sûresidir.", "Sabah-akşam, yatmadan önce.", "Vesveseden Allah'a sığınmayı düşün."),
    "Şükür duası (Allâhümme mâ asbaha bî)": ("Hadiste sabah okunduğunda günlük şükrün yerine geçtiği bildirilen duadır.", "Sabahları ve akşamları.", "Her nimetin Allah'tan olduğunu düşün."),
    "Elhamdülillâhi alâ külli hâl": ("Her hâlde hamd etmek anlamındadır.", "Güçlükte ve kolaylıkta.", "Şükrün yalnız nimette değil, sabırla da olduğunu düşün."),
    "Elhamdülillâhi rabbil âlemîn": ("Fâtiha sûresinin ilk ayetidir.", "Her zaman, yemekten sonra, bir iş bitince.", "Âlemlerin Rabbine hamdi düşün."),
    "Rabbişrah lî sadrî": ("Tâhâ sûresi 25-28. ayetlerde Hz. Mûsâ'nın duasıdır.", "Sınav, konuşma ve zor bir göreve başlarken.", "Göğsün açılması, işin kolaylaşması ve sözün anlaşılması için dua et."),
    "Rabbenâ lâ tüziğ kulûbenâ": ("Âl-i İmrân sûresi 8. ayette geçen hidayette sebat duasıdır.", "Namaz sonrası, geceleri.", "Kalbin Allah'ın elinde olduğunu ve hidayette sebat dilemeyi düşün."),
    "Yâ Kalbe'l-mukallibe": ("Hadislerde Peygamberimizin sıkça yaptığı, kalbin dinde sabit kalması duasıdır.", "Gün içinde, sık sık.", "Kalplerin değişken olduğunu ve sebat dilemeyi düşün."),
    "Furkân 74 (aile duası)": ("Furkân sûresi 74. ayette eşler ve çocuklar için yapılan duadır.", "Aile için dua ederken.", "Evini huzur ve takvâ yuvası yapmaya niyet et."),
    "Hayırlı evlat duası": ("Âl-i İmrân sûresi 38. ayette Hz. Zekeriyyâ'nın hayırlı evlat için yaptığı duadır.", "Evlat istenirken ve çocuklar için.", "Evladın Allah'ın bir emaneti olduğunu düşün."),
    "Anne baba için dua": ("İsrâ sûresi 24. ayette anne baba için öğretilen duadır.", "Anne baba için dua ederken.", "Küçükken sana gösterdikleri şefkati hatırla."),
    "Hacet duası (Lâ ilâhe illallâhül halîmül kerîm)": ("Hadislerde hacet sahibine öğretilen dua olarak bildirilir.", "Bir ihtiyaç ve dilek anında.", "Dileğini sakin ve güvenle Allah'a arz et."),
    "Hüsn-i hâtime duası": ("İyi bir son isteğiyle yapılan duadır.", "Gün sonunda, namaz sonrası.", "Son nefesin imanla olmasını iste."),
    "Kelime-i şehâdet": ("İslâm'a girişin ve imanın şartıdır.", "Her zaman. Özellikle ölüm hatırlandığında.", "Allah'ın birliğine ve Peygamber'in elçiliğine şahitlik et."),
}


ZIKIR_TEMALARI = [
    ("Mağfiret", "🌧️", "#7a4fb3", ["Estağfirullah", "Estağfirullâhel azîm", "Seyyidül istiğfar", "Yûnus duası (Lâ ilâhe illâ ente)", "Afv duası (Allâhümme inneke afüvvün)", "Rabbiğfir lî ve tüb aleyye", "Estağfirullâhellezî lâ ilâhe illâ hüvel hayyel kayyûm", "Rabbenâ zalemnâ enfüsenâ", "Rabbenâğfir lî ve li-vâlideyye"]),
    ("Bolluk ve rızık", "💰", "#b8860b", ["Yâ Rezzâk", "Yâ Fettâh", "Allâhümmekfinî bi helâlik", "Rızık, ilim ve amel duası", "Rabbi innî limâ enzelte", "Hüdâ, takvâ, iffet ve gınâ duası", "Estağfirullah", "Lâ havle", "Hasbünallah"]),
    ("Şifa", "🩺", "#c0392b", ["Yâ Şâfî", "Şifa duası (Allâhümme rabben-nâs)", "Eyyûb duası", "Ağrı için dua", "Felak Sûresi", "Nâs Sûresi", "İhlâs Sûresi"]),
    ("Sıkıntıdan kurtuluş", "🕊️", "#2b70c9", ["Yûnus duası (Lâ ilâhe illâ ente)", "Kerb duası (Lâ ilâhe illallâhül azîmül halîm)", "Allâhümme rahmeteke ercû", "Hasbiyallâhü lâ ilâhe illâ hû", "Hasbünallâh (Âl-i İmrân 173)", "Hasbünallah", "Lâ havle", "Yâ Hayyü yâ Kayyûm", "Hemm ve hüzün duası"]),
    ("Huzur ve sükûnet", "🌿", "#1b7f5a", ["Lâ ilâhe illallah", "Yâ Selâm", "Yâ Rahmân yâ Rahîm", "Hemm ve hüzün duası", "Rabbişrah lî sadrî", "Sübhânallah", "Allahu Ekber"]),
    ("Koruma", "🛡️", "#0e7490", ["Bismillâhillezî lâ yedurru", "Eûzü kelimâtillâhit-tâmmât", "Eûzü billâhi mineş-şeytânir racîm", "Felak Sûresi", "Nâs Sûresi", "İhlâs Sûresi", "Lâ havle"]),
    ("Şükür ve hamd", "🤍", "#d97706", ["Elhamdülillah", "Elhamdülillâhi alâ külli hâl", "Elhamdülillâhi rabbil âlemîn", "Şükür duası (Allâhümme mâ asbaha bî)", "Sübhânallahi ve bihamdih", "Sübhânallahi ve bihamdihî", "Sübhânallahil azîm", "Sübhânallah", "Allahu Ekber", "Allâhümme eînnî alâ zikrik"]),
    ("İlim ve hidayet", "📖", "#0f766e", ["Rabbi zidnî ilmâ", "Rabbişrah lî sadrî", "Rabbenâ lâ tüziğ kulûbenâ", "Yâ Kalbe'l-mukallibe", "Hüdâ, takvâ, iffet ve gınâ duası", "Rızık, ilim ve amel duası"]),
    ("Aile ve evlat", "👨‍👩‍👧", "#be185d", ["Furkân 74 (aile duası)", "Hayırlı evlat duası", "Anne baba için dua", "Rabbenâğfir lî ve li-vâlideyye"]),
    ("Salavat", "🌹", "#c2410c", ["Salavat", "Salât-ı Ibrâhîmiyye", "Allâhümme salli (kısa salavat)"]),
    ("Hacet", "🤲", "#4f46e5", ["Hacet duası (Lâ ilâhe illallâhül halîmül kerîm)", "Yâ Fettâh", "Rabbi innî limâ enzelte", "Rabbenâ âtinâ", "Ya Allah"]),
    ("Tevhid ve iman", "☝️", "#1d4ed8", ["Lâ ilâhe illallah", "Lâ ilâhe illallahü vahdehû", "Lâ ilâhe illallâh Muhammedün Resûlullâh", "Lâ ilâhe illallâh (500)", "Kelime-i şehâdet", "Âmentü"]),
    ("Âhiret ve hüsn-i hâtime", "🌅", "#475569", ["Hüsn-i hâtime duası", "Rabbenâ âtinâ", "Rabbenâğfir lî ve li-vâlideyye", "Kelime-i şehâdet"]),
]

# (ad, arapça, okunuş, anlam, hedef, (hakkında, ne zaman, düşün), eklenecek temalar)
ZIKIR_YENI = [
    ("Rabbenâğfir lenâ zünûbenâ (Âl-i İmrân 193)", "رَبَّنَا فَاغْفِرْ لَنَا ذُنُوبَنَا وَكَفِّرْ عَنَّا سَيِّئَاتِنَا وَتَوَفَّنَا مَعَ الْأَبْرَارِ",
     "Rabbenâ fağfir lenâ zünûbenâ ve keffir annâ seyyiâtinâ ve teveffenâ me'al ebrâr.",
     "Rabbimiz! Günahlarımızı bağışla, kötülüklerimizi ört ve canımızı iyilerle beraber al.", 33,
     ("Âl-i İmrân sûresi 193. ayette akıl sahiplerinin yaptığı dua olarak geçer.", "Gün sonunda, gece namazından sonra.", "Günahların bağışlanmasını ve iyilerle birlikte olmayı birlikte iste."), ["Mağfiret", "Âhiret ve hüsn-i hâtime"]),
    ("Rabbenâ lâ tüâhiznâ (Bakara 286)", "رَبَّنَا لَا تُؤَاخِذْنَا إِنْ نَسِينَا أَوْ أَخْطَأْنَا",
     "Rabbenâ lâ tüâhiznâ in nesînâ ev ahta'nâ.",
     "Rabbimiz! Unutur veya yanılırsak bizi sorumlu tutma.", 33,
     ("Bakara sûresinin son ayetlerinden olan dua.", "Gece, hata ve unutkanlıktan sonra.", "İnsan olarak kusurlarımızı ve Allah'ın affını düşün."), ["Mağfiret", "Âhiret ve hüsn-i hâtime"]),
    ("Mâide duası (Rabbenâ enzil aleynâ)", "رَبَّنَا أَنزِلْ عَلَيْنَا مَائِدَةً مِنَ السَّمَاءِ تَكُونُ لَنَا عِيدًا لِأَوَّلِنَا وَآخِرِنَا وَارْزُقْنَا وَأَنتَ خَيْرُ الرَّازِقِينَ",
     "Rabbenâ enzil aleynâ mâ'ideten mines-semâi tekûnü lenâ îden li-evvelinâ ve âhirinâ verzuknâ ve ente hayrur-râzikîn.",
     "Rabbimiz! Bize gökten bir sofra indir, ilkimiz ve sonumuz için bayram olsun. Bizi rızıklandır, sen rızık verenlerin en hayırlısısın.", 33,
     ("Mâide sûresi 114. ayette Hz. Îsâ'nın duasıdır.", "Rızık dilerken, sofra başında.", "Rızkın verenin yalnız Allah olduğunu düşün."), ["Bolluk ve rızık"]),
    ("Hayırlı konak duası (Mü'minûn 29)", "رَبِّ أَنزِلْنِي مُنزَلًا مُبَارَكًا وَأَنتَ خَيْرُ الْمُنزِلِينَ",
     "Rabbi enzilnî münzelen mübâreken ve ente hayrul münzilîn.",
     "Rabbim! Beni bereketli bir yere indir. Sen indirenlerin en hayırlısısın.", 33,
     ("Mü'minûn sûresi 29. ayette Hz. Nûh'un gemiden inerken yaptığı dua.", "Yolculuktan sonra, yeni eve veya yeni bir yere girerken.", "Yeni yerin hayır ve bereket getirmesi için dua et."), ["Bolluk ve rızık", "Hacet"]),
    ("Es'elullâhel azîm (hasta için)", "أَسْأَلُ اللَّهَ الْعَظِيمَ رَبَّ الْعَرْشِ الْعَظِيمِ أَنْ يَشْفِيَكَ",
     "Es'elullâhel azîme rabbel arşil azîmi en yeşfiyek.",
     "Büyük Allah'tan, büyük arşın Rabbinden sana şifa vermesini dilerim.", 7,
     ("Hadislerde hasta ziyaretinde yedi kez okunması bildirilen duadır.", "Hasta ziyaretinde, hasta için.", "Şifa için Allah'a dua edip tedaviyi de ihmal etme."), ["Şifa"]),
    ("Lâ be's tahûrun", "لَا بَأْسَ طَهُورٌ إِنْ شَاءَ اللَّهُ",
     "Lâ be'se tahûrun inşâallâh.",
     "Korkulacak bir şey yok, inşallah (bu hastalık günahlara) arınmadır.", 7,
     ("Hz. Peygamber'in hasta ziyaretinde söylediği bildirilen sözdür.", "Hasta ziyaretinde.", "Hastalığın sabırla karşılanırsa sevap olduğunu hatırla."), ["Şifa"]),
    ("Allâhümme âfinî fî bedenî", "اللَّهُمَّ عَافِنِي فِي بَدَنِي اللَّهُمَّ عَافِنِي فِي سَمْعِي اللَّهُمَّ عَافِنِي فِي بَصَرِي لَا إِلَٰهَ إِلَّا أَنْتَ",
     "Allâhümme âfinî fî bedenî. Allâhümme âfinî fî sem'î. Allâhümme âfinî fî basarî. Lâ ilâhe illâ ente.",
     "Allahım! Bedenime, kulağıma ve gözüme sağlık ver. Senden başka ilâh yoktur.", 3,
     ("Hadislerde sabah-akşam üçer kez okunması bildirilen sağlık duasıdır.", "Sabah ve akşam.", "Sağlığın büyük bir nimet olduğunu düşün."), ["Şifa"]),
    ("Afiyet duası (Allâhümme innî es'elüke'l-afve vel âfiye)", "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْعَفْوَ وَالْعَافِيَةَ فِي الدُّنْيَا وَالْآخِرَةِ",
     "Allâhümme innî es'elüke'l-afve vel âfiyete fid-dünyâ vel âhire.",
     "Allahım! Dünyada ve âhirette senden af ve afiyet dilerim.", 33,
     ("Hadislerde sabah-akşam okunması bildirilen duadır.", "Sabah ve akşam.", "Af ve afiyetin birlikte istendiğini fark et."), ["Şifa", "Huzur ve sükûnet"]),
    ("Kalp huzuru (Ra'd 28)", "أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ",
     "Elâ bi zikrillâhi tatmainnül kulûb.",
     "Bilin ki kalpler ancak Allah'ı anmakla huzur bulur.", 33,
     ("Ra'd sûresi 28. ayettir.", "Kaygılı ve huzursuz olduğunda.", "Huzurun zikirle bulunduğunu hatırla."), ["Huzur ve sükûnet"]),
    ("Sabır ve sebat duası (Bakara 250)", "رَبَّنَا أَفْرِغْ عَلَيْنَا صَبْرًا وَثَبِّتْ أَقْدَامَنَا",
     "Rabbenâ efrığ aleynâ sabran ve sebbit akdâmenâ.",
     "Rabbimiz! Üzerimize sabır yağdır ve ayaklarımızı sabit kıl.", 33,
     ("Bakara sûresi 250. ayette Tâlût'un askerlerinin duasıdır.", "Zorlukta ve sınanırken.", "Sabrın da Allah'tan istenen bir nimet olduğunu düşün."), ["Huzur ve sükûnet", "Sıkıntıdan kurtuluş"]),
    ("Allâhümme innî eûzü bike min zevâli ni'metik", "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنْ زَوَالِ نِعْمَتِكَ وَتَحَوُّلِ عَافِيَتِكَ وَفُجَاءَةِ نِقْمَتِكَ وَجَمِيعِ سَخَطِكَ",
     "Allâhümme innî eûzü bike min zevâli ni'metik ve tehavvüli âfiyetik ve fücâeti nikmetik ve cemîi sehatik.",
     "Allahım! Nimetinin yok olmasından, afiyetinin değişmesinden, ansızın gelecek azabından ve her türlü gazabından sana sığınırım.", 3,
     ("Hadislerde Peygamberimizin yaptığı dua olarak bildirilir.", "Sabah ve akşam.", "Nimetlerin korunmasını Allah'tan iste."), ["Koruma"]),
    ("Eûzü bi izzetillâhi ve kudretihî", "أَعُوذُ بِعِزَّةِ اللَّهِ وَقُدْرَتِهِ مِنْ شَرِّ مَا أَجِدُ وَأُحَاذِرُ",
     "Eûzü bi izzetillâhi ve kudretihî min şerri mâ ecidü ve uhâzir.",
     "Hissettiğim ve çekindiğim şeyin şerrinden Allah'ın izzetine ve kudretine sığınırım.", 7,
     ("Hadislerde acı duyulan yere elini koyup okunması bildirilen dua.", "Ağrı ve korku anında.", "Korunmanın Allah'ın gücüne sığınmakla olduğunu düşün."), ["Koruma", "Şifa"]),
    ("Şeytanın vesvesesinden sığınma (Mü'minûn 97-98)", "رَبِّ أَعُوذُ بِكَ مِنْ هَمَزَاتِ الشَّيَاطِينِ وَأَعُوذُ بِكَ رَبِّ أَنْ يَحْضُرُونِ",
     "Rabbi eûzü bike min hemezâtiş-şeyâtîn ve eûzü bike rabbi en yahdurûn.",
     "Rabbim! Şeytanların kışkırtmalarından sana sığınırım. Rabbim! Yanımda bulunmalarından da sana sığınırım.", 7,
     ("Mü'minûn sûresi 97 ve 98. ayetlerdeki sığınma duası.", "Vesvese ve öfke anında.", "Öfke ve vesvesede Allah'a sığınmayı hatırla."), ["Koruma"]),
    ("Allâhümme'nfa'nî bimâ allemtenî", "اللَّهُمَّ انْفَعْنِي بِمَا عَلَّمْتَنِي وَعَلِّمْنِي مَا يَنْفَعُنِي وَزِدْنِي عِلْمًا",
     "Allâhümme'nfa'nî bimâ allemtenî ve allimnî mâ yenfeunî ve zidnî ilmâ.",
     "Allahım! Bana öğrettiğinle beni faydalandır, bana faydalı olanı öğret ve ilmimi artır.", 33,
     ("Hadislerde ilim isteyen için öğretilen duadır.", "Ders çalışırken, okumaya başlarken.", "İlmin amelle kıymet bulduğunu düşün."), ["İlim ve hidayet"]),
    ("Kehf 10 (Rabbenâ âtinâ min ledünke rahmeten)", "رَبَّنَا آتِنَا مِنْ لَدُنْكَ رَحْمَةً وَهَيِّئْ لَنَا مِنْ أَمْرِنَا رَشَدًا",
     "Rabbenâ âtinâ min ledünke rahmeten ve heyyi' lenâ min emrinâ raşedâ.",
     "Rabbimiz! Bize katından bir rahmet ver ve işimizde bize doğruyu kolaylaştır.", 33,
     ("Kehf sûresi 10. ayette mağara arkadaşlarının duasıdır.", "Karar verirken, zor bir durumda.", "Doğru yolun ve rahmetin Allah'tan geldiğini düşün."), ["İlim ve hidayet", "Hacet"]),
    ("Fâtiha 6 (İhdinâs-sırâtal müstakîm)", "اهْدِنَا الصِّرَاطَ الْمُسْتَقِيمَ",
     "İhdinâs-sırâtal müstakîm.",
     "Bizi doğru yola ilet.", 33,
     ("Fâtiha sûresinin 6. ayetidir. Namazın her rekâtında okunur.", "Her zaman.", "Doğru yolda sebat için hidayet iste."), ["İlim ve hidayet"]),
    ("Şuarâ 83 (Rabbi heb lî hukmen)", "رَبِّ هَبْ لِي حُكْمًا وَأَلْحِقْنِي بِالصَّالِحِينَ",
     "Rabbi heb lî hukmen ve elhıknî bis-sâlihîn.",
     "Rabbim! Bana hikmet ver ve beni salihlere kat.", 33,
     ("Şuarâ sûresi 83. ayette Hz. İbrâhîm'in duasıdır.", "İlim ve hikmet isterken.", "Salihlerle birlikte olmayı iste."), ["İlim ve hidayet"]),
    ("Şükür ve salih amel duası (Neml 19)", "رَبِّ أَوْزِعْنِي أَنْ أَشْكُرَ نِعْمَتَكَ الَّتِي أَنْعَمْتَ عَلَيَّ وَعَلَىٰ وَالِدَيَّ وَأَنْ أَعْمَلَ صَالِحًا تَرْضَاهُ",
     "Rabbi evzi'nî en eşkure ni'metekelletî en'amte aleyye ve alâ vâlideyye ve en a'mele sâlihan terdâh.",
     "Rabbim! Bana ve anne babama verdiğin nimete şükretmemi ve razı olacağın salih amel işlememi bana ilham et.", 33,
     ("Neml sûresi 19. ayette Hz. Süleyman'ın duasıdır.", "Nimet geldiğinde.", "Anne babaya verilen nimetlere de şükretmeyi düşün."), ["Aile ve evlat"]),
    ("Salih evlat duası (Sâffât 100)", "رَبِّ هَبْ لِي مِنَ الصَّالِحِينَ",
     "Rabbi heb lî mines-sâlihîn.",
     "Rabbim! Bana salihlerden (bir evlat) ver.", 33,
     ("Sâffât sûresi 100. ayette Hz. İbrâhîm'in duasıdır.", "Evlat isterken.", "Çocuğun hayırlı olmasını Allah'tan iste."), ["Aile ve evlat"]),
    ("Yalnız bırakma duası (Enbiyâ 89)", "رَبِّ لَا تَذَرْنِي فَرْدًا وَأَنتَ خَيْرُ الْوَارِثِينَ",
     "Rabbi lâ tezernî ferden ve ente hayrul vârisîn.",
     "Rabbim! Beni tek başıma bırakma. Sen vârislerin en hayırlısısın.", 33,
     ("Enbiyâ sûresi 89. ayette Hz. Zekeriyyâ'nın duasıdır.", "Evlat ve yardım isterken.", "Hz. Zekeriyyâ'nın ümidini düşün."), ["Aile ve evlat"]),
    ("Namaz ve zürriyet duası (İbrâhîm 40)", "رَبِّ اجْعَلْنِي مُقِيمَ الصَّلَاةِ وَمِنْ ذُرِّيَّتِي رَبَّنَا وَتَقَبَّلْ دُعَاءِ",
     "Rabbic'alnî mukîmas-salâti ve min zürriyyetî rabbenâ ve tekabbel duâ.",
     "Rabbim! Beni ve soyumdan gelenleri namazı dosdoğru kılanlardan eyle. Rabbimiz! Duamı kabul et.", 33,
     ("İbrâhîm sûresi 40. ayette Hz. İbrâhîm'in duasıdır.", "Çocuklar için, namaz sonrası.", "Aileyle ibadeti birlikte yaşamayı düşün."), ["Aile ve evlat"]),
    ("Müslüman nesil duası (Bakara 128)", "رَبَّنَا وَاجْعَلْنَا مُسْلِمَيْنِ لَكَ وَمِنْ ذُرِّيَّتِنَا أُمَّةً مُسْلِمَةً لَكَ",
     "Rabbenâ vec'alnâ müslimeyni leke ve min zürriyyetinâ ümmeten müslimeten leke.",
     "Rabbimiz! Bizi sana teslim olanlar kıl. Soyumuzdan da sana teslim olan bir ümmet çıkar.", 33,
     ("Bakara sûresi 128. ayette Hz. İbrâhîm ve İsmâîl'in duasıdır.", "Aile ve çocuklar için.", "Gelecek nesillerin imanını da düşün."), ["Aile ve evlat"]),
    ("Güvenli yurt duası (İbrâhîm 35)", "رَبِّ اجْعَلْ هَٰذَا الْبَلَدَ آمِنًا وَاجْنُبْنِي وَبَنِيَّ أَنْ نَعْبُدَ الْأَصْنَامَ",
     "Rabbic'al hâzel beleden âminen vecnubnî ve beniyye en na'budel esnâm.",
     "Rabbim! Bu beldeyi güvenli kıl. Beni ve çocuklarımı putlara tapmaktan uzak tut.", 33,
     ("İbrâhîm sûresi 35. ayette Hz. İbrâhîm'in duasıdır.", "Aile ve yurt için dua ederken.", "Evladının imanını korumayı düşün."), ["Aile ve evlat"]),
    ("Âmennâ duası (Âl-i İmrân 53)", "رَبَّنَا آمَنَّا بِمَا أَنزَلْتَ وَاتَّبَعْنَا الرَّسُولَ فَاكْتُبْنَا مَعَ الشَّاهِدِينَ",
     "Rabbenâ âmennâ bimâ enzelte vettebe'nar-resûle fektübnâ me'aş-şâhidîn.",
     "Rabbimiz! İndirdiğine iman ettik ve peygamberine uyduk. Bizi şahitlerle beraber yaz.", 33,
     ("Âl-i İmrân sûresi 53. ayette Hz. Îsâ'nın havârilerinin duasıdır.", "İmanı tazelerken.", "İmanın ittibâ ile tamamlandığını düşün."), ["Tevhid ve iman"]),
    ("Radîtü billâhi rabben", "رَضِيتُ بِاللَّهِ رَبًّا وَبِالْإِسْلَامِ دِينًا وَبِمُحَمَّدٍ نَبِيًّا",
     "Radîtü billâhi rabben ve bil-İslâmi dînen ve bi-Muhammedin nebiyyâ.",
     "Rab olarak Allah'tan, din olarak İslâm'dan, peygamber olarak Muhammed'den razı oldum.", 3,
     ("Hadislerde sabah ve akşam üçer kez okunması bildirilen sözdür.", "Sabah ve akşam.", "Rabbine, dinine ve peygamberine razılığını yenile."), ["Tevhid ve iman"]),
    ("Bâkiyât-ı sâlihât", "سُبْحَانَ اللَّهِ وَالْحَمْدُ لِلَّهِ وَلَا إِلَٰهَ إِلَّا اللَّهُ وَاللَّهُ أَكْبَرُ",
     "Sübhânallâhi velhamdülillâhi ve lâ ilâhe illallâhü vallâhü ekber.",
     "Allah'ı her eksiklikten uzak tutarım, hamd Allah'ındır, Allah'tan başka ilâh yoktur, Allah en büyüktür.", 33,
     ("Kalıcı güzel işler anlamında anılan zikirlerdir.", "Namaz sonrası ve gün içinde.", "Dört ifadenin her birinin anlamını düşün."), ["Tevhid ve iman"]),
    ("Yûsuf 101 (Teveffenî müslimen)", "تَوَفَّنِي مُسْلِمًا وَأَلْحِقْنِي بِالصَّالِحِينَ",
     "Teveffenî müslimen ve elhıknî bis-sâlihîn.",
     "Rabbim! Canımı Müslüman olarak al ve beni salihlere kat.", 33,
     ("Yûsuf sûresi 101. ayette Hz. Yûsuf'un duasıdır.", "Gün sonunda.", "Son nefesin imanla olmasını iste."), ["Âhiret ve hüsn-i hâtime"]),
    ("Kolay hesap duası", "اللَّهُمَّ حَاسِبْنِي حِسَابًا يَسِيرًا",
     "Allâhümme hâsibnî hisâben yesîrâ.",
     "Allahım! Beni kolay bir hesapla hesaba çek.", 33,
     ("Hadislerde Peygamberimizin namazda yaptığı dua olarak bildirilir.", "Namazlarda ve gün sonunda.", "Hesap gününü hatırlayıp hazırlık yap."), ["Âhiret ve hüsn-i hâtime"]),
    ("Cennet ve cehennemden sığınma duası", "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْجَنَّةَ وَأَعُوذُ بِكَ مِنَ النَّارِ",
     "Allâhümme innî es'elükel cennete ve eûzü bike minen nâr.",
     "Allahım! Senden cenneti isterim ve cehennemden sana sığınırım.", 33,
     ("Hadislerde Peygamberimizin öğrettiği dua olarak bildirilir.", "Namaz sonrası ve her zaman.", "Âhiret hedefini gündeme taşı."), ["Âhiret ve hüsn-i hâtime"]),
    ("Âl-i İmrân 191 (Rabbenâ mâ halakte)", "رَبَّنَا مَا خَلَقْتَ هَٰذَا بَاطِلًا سُبْحَانَكَ فَقِنَا عَذَابَ النَّارِ",
     "Rabbenâ mâ halakte hâzâ bâtılan sübhâneke fekınâ azâben nâr.",
     "Rabbimiz! Bunu boşuna yaratmadın. Seni tenzih ederiz. Bizi ateşin azabından koru.", 33,
     ("Âl-i İmrân sûresi 191. ayettir.", "Gece, kâinat üzerine düşünürken.", "Yaratılışın hikmetini ve âhireti düşün."), ["Âhiret ve hüsn-i hâtime", "Koruma"]),
    ("Salât-ı Ümmiyye", "اللَّهُمَّ صَلِّ عَلَى مُحَمَّدٍ النَّبِيِّ الْأُمِّيِّ وَعَلَى آلِهِ وَسَلِّمْ",
     "Allâhümme salli alâ Muhammedinin-nebiyyil ümmiyyi ve alâ âlihî ve sellim.",
     "Allahım! Ümmî peygamber Muhammed'e ve ailesine salât ve selâm eyle.", 100,
     ("Salavatın yaygın bir biçimidir.", "Cuma günü, dua öncesi ve sonrası.", "Peygamberimize olan sevgi ve saygıyı düşün."), ["Salavat"]),
    ("Salavat (Muhammed ve âli)", "اللَّهُمَّ صَلِّ عَلَى مُحَمَّدٍ وَعَلَى آلِ مُحَمَّدٍ",
     "Allâhümme salli alâ Muhammedin ve alâ âli Muhammed.",
     "Allahım! Muhammed'e ve Muhammed'in âline salât eyle.", 100,
     ("Salavatın kısa ve yaygın biçimidir.", "Her zaman.", "Kısa da olsa içten salavat getir."), ["Salavat"]),
    ("Sallallâhü aleyhi ve sellem", "صَلَّى اللَّهُ عَلَيْهِ وَسَلَّمَ",
     "Sallallâhü aleyhi ve sellem.",
     "Allah ona salât ve selâm eylesin.", 100,
     ("Peygamberimizin adı anıldığında söylenen salavattır.", "Peygamberimizin adı anıldığında.", "Her anışta sevgiyle söyle."), ["Salavat"]),
    ("Es-salâtü ves-selâmü aleyke yâ Resûlallâh", "الصَّلَاةُ وَالسَّلَامُ عَلَيْكَ يَا رَسُولَ اللَّهِ",
     "Es-salâtü ves-selâmü aleyke yâ Resûlallâh.",
     "Ey Allah'ın elçisi! Sana salât ve selâm olsun.", 100,
     ("Peygamberimize yöneltilen yaygın bir selâm ve salavattır.", "Her zaman, Medine ziyaretinde.", "Peygamberimizi huzurunda gibi saygıyla anmayı düşün."), ["Salavat"]),
    ("Allâhümme bârik alâ Muhammed", "اللَّهُمَّ بَارِكْ عَلَى مُحَمَّدٍ وَعَلَى آلِ مُحَمَّدٍ",
     "Allâhümme bârik alâ Muhammedin ve alâ âli Muhammed.",
     "Allahım! Muhammed'e ve Muhammed'in âline bereket ver.", 100,
     ("Salât-ı İbrâhîmiyye'nin bereket dileyen bölümüdür.", "Her zaman.", "Bereketin Peygamber'in izinde olduğunu düşün."), ["Salavat"]),
    ("Aleyhisselâtü ves-selâm", "عَلَيْهِ الصَّلَاةُ وَالسَّلَامُ",
     "Aleyhis-salâtü ves-selâm.",
     "Ona salât ve selâm olsun.", 100,
     ("Peygamberlerin adı anıldığında söylenen kısa salavattır.", "Peygamber adı anıldığında.", "Peygamberlere saygıyı sürdür."), ["Salavat"]),
    ("Es-salâtü ves-selâmü aleyke yâ Habîballâh", "الصَّلَاةُ وَالسَّلَامُ عَلَيْكَ يَا حَبِيبَ اللَّهِ",
     "Es-salâtü ves-selâmü aleyke yâ Habîballâh.",
     "Ey Allah'ın sevgilisi! Sana salât ve selâm olsun.", 100,
     ("Peygamberimize yöneltilen yaygın bir salavattır.", "Her zaman.", "Peygamberimizin Allah katındaki değerini düşün."), ["Salavat"]),
]
# mevcut zikirlerin ek temaları
ZIKIR_EK_TEMA = {
    "Huzur ve sükûnet": ["Hasbiyallâhü lâ ilâhe illâ hû", "Yâ Hayyü yâ Kayyûm"],
    "Hacet": ["Hasbünallah", "Rabbişrah lî sadrî", "Yâ Rezzâk"],
    "Tevhid ve iman": ["İhlâs Sûresi"],
}


for _y in ZIKIR_YENI:
    ZIKIRLER.append(_y[:5])
    ZIKIR_BILGI[_y[0]] = _y[5]
    for _t in ZIKIR_TEMALARI:
        if _t[0] in _y[6]:
            _t[3].append(_y[0])
for _t, _adlar in ZIKIR_EK_TEMA.items():
    for _k in ZIKIR_TEMALARI:
        if _k[0] == _t:
            _k[3].extend(x for x in _adlar if x not in _k[3])

# ---------- 10 Günde Kur'an: Elifba Yolu aşamalarını 10 güne böler ----------
ONGUN = [
    {"baslik": "İlk harfler ve harekeler", "asamalar": [0, 1], "hedef": "İlk 7 harfi (ا ب ت ث ج ح خ) ve üstün, esre, ötreyi tanımak.",
     "gorevler": ["Her harfin adını ve sesini yüksek sesle söyle.", "Harf kartlarında ayrı, başta, ortada ve sonda yazılışlarına bak.", "Gün sonunda harfleri hecelerle tekrar oku (ba, bi, bu)."]},
    {"baslik": "Yeni harfler, kalın ve ince sesler", "asamalar": [2, 3], "hedef": "8 harf daha: د ذ ر ز س ش ص ض. Kalın harflerde “a” ve “ı” sesine dikkat.",
     "gorevler": ["Dünkü 7 harfi kartlara bakmadan tekrar et.", "ص ve ض harflerinin kalın okunduğunu yüksek sesle dene."]},
    {"baslik": "Alfabenin tamamı", "asamalar": [4, 5, 6], "hedef": "Kalan 13 harf. Gün sonunda 28 harfin hepsini tanımak.",
     "gorevler": ["28 harfi sırayla, adıyla say.", "Bağlanmayan harfleri (ا د ذ ر ز و) say."]},
    {"baslik": "Harfleri birleştirmek", "asamalar": [7, 8], "hedef": "Harflerin kelime içinde bağlanması ve ilk birleşik kelimeleri okumak.",
     "gorevler": ["Üç kelimeyi harf harf ayırıp tekrar birleştirerek oku.", "Bir kelimeyi deftere yazmayı dene."]},
    {"baslik": "Med ve cezm", "asamalar": [9, 10], "hedef": "Sesi uzatan med harfleri ve harfi sessiz okutan cezm.",
     "gorevler": ["Âmin, kâle, nûr gibi kelimelerde uzatmayı fark et.", "Cezmli harfi önceki harfe bağlayarak oku."]},
    {"baslik": "Şedde ve tenvin", "asamalar": [11, 12], "hedef": "İki kez okunan şeddeli harf ve sonda “n” sesi veren tenvin.",
     "gorevler": ["Rabbe, hakk gibi kelimelerde şeddeyi vurgula.", "Tenvinli kelimelerin sonundaki “n” sesini söyle."]},
    {"baslik": "Peygamber isimleri ve Lafzatullah", "asamalar": [13, 14], "hedef": "Okuduklarını pekiştirmek ve Allah lafzının kalın ya da ince okunuşunu ayırmak.",
     "gorevler": ["10 peygamber ismini sesli oku.", "Allah lafzının önündeki harekeye bakıp lamın kalın ya da ince olduğunu söyle."]},
    {"baslik": "Dua ve zikir ifadeleri", "asamalar": [15], "hedef": "Günlük hayatta ve namazda en çok okunan ifadeleri okuyabilmek.",
     "gorevler": ["Namaz Tesbihatı kartındaki ifadeleri harekelerine bakarak oku.", "Bir zikri Günlük Zikir bölümünde 33 kez çek."]},
    {"baslik": "İlk sûreleri okumak", "asamalar": [16], "hedef": "Fâtiha, Kevser, Asr ve İhlâs sûrelerini kendin okumak.",
     "gorevler": ["Her ayeti önce kendin oku, sonra okunuşuyla karşılaştır.", "Bu sûreleri Kur'an'ı Anlıyorum bölümündeki konulara bağla (örnek: 30. cüz)."]},
    {"baslik": "Sınav ve devam", "asamalar": [17], "hedef": "Elifba sınavını geçmek ve okumaya devam planı yapmak.",
     "gorevler": ["Hatim Takibi'nde 1. cüzü okumaya başla.", "Kısa Sûreler bölümünden bir sûre seçip ezberlemeye başla."]},
]
ONGUN_NOT = ("10 günlük plan, Kur'an okumaya giriş içindir: harfleri tanıma, harekeleri ve birleşik kelimeleri okuma. "
             "Akıcı okuma ve tecvid için bir hocadan düzenli ders almak ve her gün tekrar etmek gerekir.")

# ---------- Elif-Ba Kitabı: sayfa sayfa tablolar ve alıştırmalar ----------
# Düzen, Diyanet Elif-Ba kitabının konu sırasını izler (1. Harfler, 2. Yazılışlar, 3. Harekeler, 4. Cezm, 5. Şedde).
# Kelime ve alıştırma listeleri bu uygulama için hazırlanmıştır, kitaptan alınmamıştır.
KITAP_SIRA = "ابتثجحخدذرزسشصضطظعغفقكلمنوهي"
KITAP_KALIN = "خصضطظغق"
# harf: (başta, ortada, sonda) örnek kelimeleri; aranan harf sırasıyla ilk, ortadaki ve son harftir
KITAP_YAZILIS = {
    "ا": ("اسم", "كاتب", "دعا"), "ب": ("بيت", "كبير", "ذهب"), "ت": ("تمر", "فتح", "وقت"),
    "ث": ("ثمر", "كثر", "بعث"), "ج": ("جبل", "رجل", "خرج"), "ح": ("حمد", "سحر", "صبح"),
    "خ": ("خبر", "شخص", "نسخ"), "د": ("دخل", "ندم", "ولد"), "ذ": ("ذكر", "كذب", "نبذ"),
    "ر": ("رحم", "كرم", "بحر"), "ز": ("زرع", "عزم", "خبز"), "س": ("سمع", "مسجد", "نفس"),
    "ش": ("شرب", "عشر", "عرش"), "ص": ("صبر", "حصل", "نقص"), "ض": ("ضرب", "حضر", "مرض"),
    "ط": ("طلب", "بطن", "وسط"), "ظ": ("ظلم", "نظر", "وعظ"), "ع": ("علم", "بعد", "جمع"),
    "غ": ("غفر", "بغض", "بلغ"), "ف": ("فهم", "كفر", "صرف"), "ق": ("قلب", "فقر", "صدق"),
    "ك": ("كتب", "سكن", "ملك"), "ل": ("لبن", "قلب", "جمل"), "م": ("مطر", "نمر", "علم"),
    "ن": ("نصر", "منع", "حسن"), "ه": ("هلك", "جهل", "وجه"), "و": ("وعد", "ثور", "عدو"),
    "ي": ("يوم", "بيت", "علي"),
}
# (Arapça, okunuş)
KITAP_ALISTIRMA1 = [
    ("حَمَلَ", "hamele"), ("نَصَرَ", "nasara"), ("غَفَرَ", "gafera"), ("صَبَرَ", "sabera"),
    ("ظَلَمَ", "zaleme"), ("طَلَبَ", "taleba"), ("بَعَثَ", "be'ase"), ("جَمَعَ", "cemea"),
    ("حَسِبَ", "hasibe"), ("شَهِدَ", "şehide"), ("فَرِحَ", "ferihe"), ("كَبُرَ", "kebüre"),
    ("حَسُنَ", "hasune"), ("ثَقُلَ", "sekule"), ("وَجَدَ", "vecede"), ("وَعَدَ", "veade"),
    ("ذَكَرَ", "zekere"), ("مَلَكَ", "meleke"), ("حَكَمَ", "hakeme"), ("عَمِلَ", "amile"),
    ("سَجَدَ", "secede"), ("صَدَقَ", "sadaka"), ("ضَحِكَ", "dahike"), ("غَضِبَ", "gadibe"),
]
KITAP_ALISTIRMA2 = [
    ("يَوْمُ", "yevmu"), ("بَحْرُ", "bahru"), ("شَمْسُ", "şemsu"), ("قَلْبُ", "kalbu"),
    ("عِلْمُ", "ilmu"), ("حَمْدُ", "hamdu"), ("ذِكْرُ", "zikru"), ("صَبْرُ", "sabru"),
    ("فَتْحُ", "fethu"), ("نَفْسُ", "nefsu"), ("أَرْضُ", "ardu"), ("عَدْلُ", "adlu"),
    ("وَعْدُ", "va'du"), ("رِزْقُ", "rızku"), ("حُكْمُ", "hukmu"), ("مِنْ", "min"),
    ("عَنْ", "an"), ("بَلْ", "bel"), ("قُلْ", "kul"), ("لَمْ", "lem"),
    ("هُمْ", "hum"), ("كَمْ", "kem"), ("أَمْ", "em"), ("لَكُمْ", "leküm"),
]
KITAP_ALISTIRMA3 = [
    ("رَبُّ", "rabbu"), ("حَقُّ", "hakku"), ("كُلُّ", "kullu"), ("أُمُّ", "ummu"),
    ("عَلَّمَ", "allame"), ("قَدَّمَ", "kaddeme"), ("حَرَّمَ", "harrame"), ("نَزَّلَ", "nezzele"),
    ("سَبَّحَ", "sebbeha"), ("ظَنَّ", "zanne"), ("مَدَّ", "medde"), ("رَدَّ", "radde"),
    ("شَدَّ", "şadde"), ("حَجَّ", "hacce"), ("عَدَّ", "adde"), ("فَرَّ", "ferre"),
    ("مَرَّ", "merre"), ("بَرَّ", "berre"), ("جَنَّةُ", "cennetu"), ("ثُمَّ", "summe"),
    ("إِنَّ", "inne"), ("أَنَّ", "enne"), ("لَعَلَّ", "lealle"), ("كَذَّبَ", "kezzebe"),
]
KITAP_YAZILIS_OK = {
    "ا": ("ism", "kâtib", "duâ"), "ب": ("beyt", "kebîr", "zeheb"), "ت": ("temr", "feth", "vakt"),
    "ث": ("semer", "keser", "be's"), "ج": ("cebel", "racul", "harac"), "ح": ("hamd", "sahar", "subh"),
    "خ": ("haber", "şahs", "nesh"), "د": ("dehal", "nedem", "veled"), "ذ": ("zikr", "kezeb", "nebz"),
    "ر": ("rahm", "kerem", "bahr"), "ز": ("zer'", "azm", "hubz"), "س": ("sem'", "mescid", "nefs"),
    "ش": ("şürb", "aşr", "arş"), "ص": ("sabr", "hasal", "naks"), "ض": ("darb", "hadar", "maraz"),
    "ط": ("talab", "batn", "vasat"), "ظ": ("zulm", "nazar", "va'z"), "ع": ("ilm", "ba'd", "cem'"),
    "غ": ("gafr", "bugz", "belag"), "ف": ("fehm", "küfr", "sarf"), "ق": ("kalb", "fakr", "sidk"),
    "ك": ("ketebe", "sekene", "meleke"), "ل": ("leben", "kalb", "cemel"), "م": ("matar", "nemr", "alem"),
    "ن": ("nasr", "men'", "hasen"), "ه": ("helek", "cehl", "vech"), "و": ("va'd", "sevr", "aduvv"),
    "ي": ("yevm", "beyt", "ali"),
}
KITAP_SURE_NO = {"Fâtiha": 1, "Kevser": 108, "Asr": 103, "İhlâs": 112}
KITAP_ALISTIRMA1B = [
    ("رَزَقَ", "razaka"), ("رَجَعَ", "raceâ"), ("قَرَأَ", "kara'a"), ("ضَرَبَ", "darabe"),
    ("ظَهَرَ", "zahera"), ("رَفَعَ", "rafea"), ("خَلَقَ", "halaka"), ("كَتَبَ", "ketebe"),
    ("عَلِمَ", "alime"), ("فَتَحَ", "fetaha"), ("قَتَلَ", "katele"), ("دَخَلَ", "dehale"),
    ("خَرَجَ", "harace"), ("سَكَنَ", "sekene"), ("عَبَدَ", "abede"), ("ذَهَبَ", "zehebe"),
    ("نَزَلَ", "nezele"), ("خَسِرَ", "hasire"), ("لَبِسَ", "lebise"), ("شَرِبَ", "şeribe"),
    ("رَحِمَ", "rahime"), ("طَهُرَ", "tahüre"), ("قَرُبَ", "karube"), ("كَرُمَ", "kerume"),
]
KITAP_ALISTIRMA2B = [
    ("مُسْلِمُ", "müslimu"), ("أَصْلُ", "aslu"), ("أَهْلُ", "ehlu"), ("جَهْلُ", "cehlu"),
    ("خَلْقُ", "halku"), ("خَيْرُ", "hayru"), ("سَعْيُ", "sa'yu"), ("ضَرْبُ", "darbu"),
    ("طِفْلُ", "tıflu"), ("ظُلْمُ", "zulmu"), ("عَقْلُ", "aklu"), ("غَيْبُ", "gaybu"),
    ("فَضْلُ", "fadlu"), ("قَوْلُ", "kavlu"), ("كَيْفَ", "keyfe"), ("لَيْتَ", "leyte"),
    ("عِنْدَ", "inde"), ("كُنْتُ", "küntü"), ("أَنْتُمْ", "entüm"), ("نَحْنُ", "nahnu"),
    ("يَعْلَمُ", "ya'lemu"), ("يَكْتُبُ", "yektübu"), ("تَعْبُدُ", "ta'budu"), ("مُؤْمِنُ", "mü'minu"),
]
KITAP_ALISTIRMA3B = [
    ("رَبَّنَا", "rabbenâ"), ("إِنَّا", "innâ"), ("مُحَمَّدُ", "muhammedu"), ("مُعَلِّمُ", "muallimu"),
    ("يُعَلِّمُ", "yuallimu"), ("يُحَرِّمُ", "yuharrimu"), ("صَلَّى", "sallâ"), ("سَمَّى", "semmâ"),
    ("حَتَّى", "hattâ"), ("أَمَّا", "emmâ"), ("إِمَّا", "immâ"), ("ضَالِّينَ", "dâllîn"),
    ("جَنَّاتُ", "cennâtu"), ("مَسَّ", "messe"), ("ظَلَّ", "zalle"), ("خَفَّ", "haffe"),
    ("شَقَّ", "şakka"), ("صَدَّقَ", "saddaka"), ("كَسَّرَ", "kesser"), ("ضَلَّ", "dalle"),
    ("نَجَّى", "neccâ"), ("زَكَّى", "zekkâ"), ("وَلَّى", "vellâ"), ("عَمَّ", "amme"),
]
KITAP_MED = [
    ("بَابُ", "bâbu"), ("كِتَابُ", "kitâbu"), ("نُورُ", "nûru"), ("قَالَ", "kâle"),
    ("قِيلَ", "kîle"), ("يَقُولُ", "yekûlu"), ("جَاءَ", "câe"), ("دِينُ", "dînu"),
    ("مَالُ", "mâlu"), ("نَاسُ", "nâsu"), ("طَالِبُ", "tâlibu"), ("حَامِدُ", "hâmidu"),
    ("ظَالِمُ", "zâlimu"), ("كَاتِبُ", "kâtibu"), ("رَحِيمُ", "rahîmu"), ("كَرِيمُ", "kerîmu"),
    ("عَظِيمُ", "azîmu"), ("عَلِيمُ", "alîmu"), ("قَدِيرُ", "kadîru"), ("خَبِيرُ", "habîru"),
    ("غَفُورُ", "gafûru"), ("شَكُورُ", "şekûru"), ("صَبُورُ", "sabûru"), ("سَمِيعُ", "semîu"),
]
KITAP_HANCER = [
    ("هَٰذَا", "hâzâ"), ("ذَٰلِكَ", "zâlike"), ("ٱلرَّحْمَٰنِ", "er-rahmâni"), ("ٱلْعَٰلَمِينَ", "el-âlemîn"),
    ("صِرَٰطَ", "sırâta"), ("مَٰلِكِ", "mâliki"), ("لَٰكِنْ", "lâkin"), ("إِلَٰهُ", "ilâhu"),
]
KITAP_TENVIN = [
    ("كِتَابٌ", "kitâbun"), ("رَجُلٌ", "raculun"), ("بَيْتٌ", "beytun"), ("عِلْمٌ", "ilmun"),
    ("نُورٌ", "nûrun"), ("أَمْرٌ", "emrun"), ("قَلْبٌ", "kalbun"), ("يَوْمٌ", "yevmun"),
    ("مَالٌ", "mâlun"), ("ظُلْمٌ", "zulmun"), ("رَحْمَةٌ", "rahmetun"), ("جَنَّةٌ", "cennetun"),
    ("بَيْتٍ", "beytin"), ("رَجُلٍ", "raculin"), ("عِلْمٍ", "ilmin"), ("يَوْمٍ", "yevmin"),
    ("نُورٍ", "nûrin"), ("قَلْبٍ", "kalbin"), ("كِتَابًا", "kitâben"), ("رَجُلًا", "raculen"),
    ("عِلْمًا", "ilmen"), ("شَيْئًا", "şey'en"), ("أَمْرًا", "emren"), ("نُورًا", "nûren"),
]
KITAP_KAMERI = [
    ("الْأَمْرُ", "el-emru"), ("الْبَابُ", "el-bâbu"), ("الْجَبَلُ", "el-cebelu"), ("الْحَمْدُ", "el-hamdu"),
    ("الْخَبَرُ", "el-haberu"), ("الْعِلْمُ", "el-ilmu"), ("الْغَفُورُ", "el-gafûru"), ("الْفَتْحُ", "el-fethu"),
    ("الْقَمَرُ", "el-kameru"), ("الْكِتَابُ", "el-kitâbu"), ("الْمَالُ", "el-mâlu"), ("الْهُدَى", "el-hüdâ"),
    ("الْوَقْتُ", "el-vaktu"), ("الْيَوْمُ", "el-yevmu"),
]
KITAP_SEMSI = [
    ("التَّمْرُ", "et-temru"), ("الثَّمَرُ", "es-semeru"), ("الدِّينُ", "ed-dînu"), ("الذِّكْرُ", "ez-zikru"),
    ("الرَّبُّ", "er-rabbu"), ("الزَّمَنُ", "ez-zemenu"), ("السَّمَاءُ", "es-semâu"), ("الشَّمْسُ", "eş-şemsu"),
    ("الصَّبْرُ", "es-sabru"), ("الضُّحَى", "ed-duhâ"), ("الطَّلَبُ", "et-talebu"), ("الظُّلْمُ", "ez-zulmu"),
    ("اللَّيْلُ", "el-leylu"), ("النُّورُ", "en-nûru"),
]
KITAP_HEMZE = [
    ("أَمَرَ", "emere"), ("إِنَّ", "inne"), ("أُمَّ", "umme"), ("سَأَلَ", "se'ele"),
    ("مُؤْمِنُ", "mü'minu"), ("سُئِلَ", "süile"), ("جُزْءُ", "cüz'ü"), ("شَيْءُ", "şey'u"),
]
KITAP_TA = [
    ("رَحْمَةُ", "rahmetu (durunca rahmeh)"), ("جَنَّةُ", "cennetu (durunca cenneh)"),
    ("صَلَاةُ", "salâtu (durunca salâh)"), ("زَكَاةُ", "zekâtu (durunca zekâh)"),
    ("كَلِمَةُ", "kelimetu (durunca kelimeh)"), ("سُورَةُ", "sûretu (durunca sûreh)"),
]
# (okuyarak devam, durunca, okunuş durunca)
KITAP_VAKIF = [
    ("كِتَابٌ", "كِتَابْ", "kitâb"), ("رَجُلٌ", "رَجُلْ", "racul"), ("عِلْمٍ", "عِلْمْ", "ilm"),
    ("بَيْتٍ", "بَيْتْ", "beyt"), ("كِتَابًا", "كِتَابَا", "kitâbâ"), ("نُورًا", "نُورَا", "nûrâ"),
    ("رَحْمَةٌ", "رَحْمَهْ", "rahmeh"), ("جَنَّةٌ", "جَنَّهْ", "cenneh"), ("ٱلْعَٰلَمِينَ", "ٱلْعَٰلَمِينْ", "el-âlemîn"),
    ("ٱلرَّحِيمُ", "ٱلرَّحِيمْ", "er-rahîm"), ("نَسْتَعِينُ", "نَسْتَعِينْ", "nestaîn"), ("أَحَدٌ", "أَحَدْ", "ehad"),
]


def _kitap_hece(h, v):
    """Harf + hareke indeksi (0 üstün, 1 esre, 2 ötre) -> (Arapça, okunuş)."""
    sesli = ("a", "ı", "u") if h[3] else ("e", "i", "u")
    return h[0] + ("َ", "ِ", "ُ")[v], h[2] + sesli[v]


def _kitap_hece_cift():
    import random as _r
    rnd = _r.Random(7)
    havuz = [h for h in HARFLER if h[0] not in "اع"]
    sonuc = []
    for _ in range(16):
        a, b = rnd.sample(havuz, 2)
        va, vb = rnd.randrange(3), rnd.randrange(3)
        (ar1, o1), (ar2, o2) = _kitap_hece(a, va), _kitap_hece(b, vb)
        sonuc.append((ar1 + ar2, f"{ar1} + {ar2}", o1 + o2))
    return sonuc


KITAP_HECE = _kitap_hece_cift()

# ---------- Günlük dualar ----------
DUALAR = [
    ("Uykudan uyanınca", "الْحَمْدُ لِلَّهِ الَّذِي أَحْيَانَا بَعْدَ مَا أَمَاتَنَا وَإِلَيْهِ النُّشُورُ",
     "Elhamdülillâhillezî ahyânâ ba'de mâ emâtenâ ve ileyhin-nüşûr.",
     "Bizi öldürdükten sonra dirilten Allah'a hamd olsun. Dönüş O'nadır."),
    ("Uyumadan önce", "بِاسْمِكَ اللَّهُمَّ أَمُوتُ وَأَحْيَا",
     "Bismikellâhümme emûtü ve ahyâ.",
     "Allah'ım, senin adınla ölür (uyur), senin adınla dirilirim (uyanırım)."),
    ("Yemekten önce", "بِسْمِ اللَّهِ",
     "Bismillâh.", "Allah'ın adıyla."),
    ("Yemekten sonra", "الْحَمْدُ لِلَّهِ الَّذِي أَطْعَمَنَا وَسَقَانَا وَجَعَلَنَا مُسْلِمِينَ",
     "Elhamdülillâhillezî et'amenâ ve sekânâ ve cealenâ müslimîn.",
     "Bizi yediren, içiren ve Müslüman kılan Allah'a hamd olsun."),
    ("Evden çıkarken", "بِسْمِ اللَّهِ تَوَكَّلْتُ عَلَى اللَّهِ لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ",
     "Bismillâhi tevekkeltü alallâh, lâ havle ve lâ kuvvete illâ billâh.",
     "Allah'ın adıyla, Allah'a tevekkül ettim. Güç ve kuvvet ancak Allah'ladır."),
    ("Eve girerken", "بِسْمِ اللَّهِ وَلَجْنَا وَبِسْمِ اللَّهِ خَرَجْنَا وَعَلَى اللَّهِ رَبِّنَا تَوَكَّلْنَا",
     "Bismillâhi velecnâ ve bismillâhi harecnâ ve alâllâhi rabbinâ tevekkelnâ.",
     "Allah'ın adıyla girdik, Allah'ın adıyla çıktık ve Rabbimiz Allah'a tevekkül ettik."),
    ("Giyinirken", "الْحَمْدُ لِلَّهِ الَّذِي كَسَانِي هَذَا وَرَزَقَنِيهِ مِنْ غَيْرِ حَوْلٍ مِنِّي وَلَا قُوَّةٍ",
     "Elhamdülillâhillezî keseânî hâzâ ve razakanîhi min gayri havlin minnî ve lâ kuvve.",
     "Bunu bana giydiren ve benim bir güç ve kuvvetim olmadan bana rızık olarak veren Allah'a hamd olsun."),
    ("Aynaya bakarken", "اللَّهُمَّ أَنْتَ حَسَّنْتَ خَلْقِي فَحَسِّنْ خُلُقِي",
     "Allâhümme ente hassente halkî fehassin hulukî.",
     "Allah'ım! Yaratılışımı güzel yaptın, ahlâkımı da güzel eyle."),
    ("Tuvalete girerken", "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْخُبُثِ وَالْخَبَائِثِ",
     "Allâhümme innî eûzü bike minel-hubüsi vel-habâis.",
     "Allah'ım! Pislikten ve pis şeylerden sana sığınırım."),
    ("Tuvaletten çıkarken", "غُفْرَانَكَ",
     "Gufrâneke.", "Allah'ım! Bağışlamanı dilerim."),
    ("Camiye girerken", "اللَّهُمَّ افْتَحْ لِي أَبْوَابَ رَحْمَتِكَ",
     "Allâhümmeftah lî ebvâbe rahmetik.",
     "Allah'ım! Bana rahmet kapılarını aç."),
    ("Camiden çıkarken", "اللَّهُمَّ إِنِّي أَسْأَلُكَ مِنْ فَضْلِكَ",
     "Allâhümme innî es'elüke min fadlik.",
     "Allah'ım! Senden lütfunu isterim."),
    ("Sabah dualarından", "اللَّهُمَّ بِكَ أَصْبَحْنَا وَبِكَ أَمْسَيْنَا وَبِكَ نَحْيَا وَبِكَ نَمُوتُ وَإِلَيْكَ النُّشُورُ",
     "Allâhümme bike asbahnâ ve bike emseynâ ve bike nahyâ ve bike nemûtü ve ileyken-nüşûr.",
     "Allah'ım! Seninle sabahladık, seninle akşamladık; seninle yaşar, seninle ölürüz. Dönüş sanadır."),
    ("Araca binerken", "سُبْحَانَ الَّذِي سَخَّرَ لَنَا هَذَا وَمَا كُنَّا لَهُ مُقْرِنِينَ وَإِنَّا إِلَى رَبِّنَا لَمُنْقَلِبُونَ",
     "Sübhânellezî sehhara lenâ hâzâ ve mâ künnâ lehû mukrinîn ve innâ ilâ rabbinâ le munkalibûn.",
     "Bunu bizim emrimize veren Allah'ı tenzih ederiz; yoksa biz buna güç yetiremezdik. Biz elbette Rabbimize döneceğiz. (Zuhruf, 13-14)"),
    ("Hasta için şifa duası", "أَذْهِبِ الْبَأْسَ رَبَّ النَّاسِ وَاشْفِ أَنْتَ الشَّافِي لَا شِفَاءَ إِلَّا شِفَاؤُكَ شِفَاءً لَا يُغَادِرُ سَقَمًا",
     "Ezhibil-be's rabben-nâs, veşfi enteş-şâfî lâ şifâe illâ şifâüke şifâen lâ yügâdirü sekamâ.",
     "Ey insanların Rabbi! Sıkıntıyı gider, şifa ver; şifa veren sensin. Senin şifandan başka şifa yoktur. Hiçbir hastalık bırakmayan bir şifa ver."),
    ("Musibet anında", "إِنَّا لِلَّهِ وَإِنَّا إِلَيْهِ رَاجِعُونَ",
     "İnnâ lillâhi ve innâ ileyhi râci'ûn.",
     "Biz Allah'a aitiz ve O'na döneceğiz. (Bakara, 156)"),
    ("Dünya ve âhiret iyiliği için", "رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ",
     "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr.",
     "Rabbimiz! Bize dünyada da iyilik ver, âhirette de iyilik ver ve bizi ateş azabından koru. (Bakara, 201)"),
    ("İlim artması için", "رَبِّ زِدْنِي عِلْمًا",
     "Rabbi zidnî ilmâ.", "Rabbim! İlmimi artır. (Tâhâ, 114)"),
    ("Sıkıntıda kolaylık için", "رَبِّ اشْرَحْ لِي صَدْرِي وَيَسِّرْ لِي أَمْرِي",
     "Rabbişrah lî sadrî ve yessir lî emrî.",
     "Rabbim! Gönlüme genişlik ver ve işimi kolaylaştır. (Tâhâ, 25-26)"),
    ("Bağışlanma için", "رَبَّنَا ظَلَمْنَا أَنْفُسَنَا وَإِنْ لَمْ تَغْفِرْ لَنَا وَتَرْحَمْنَا لَنَكُونَنَّ مِنَ الْخَاسِرِينَ",
     "Rabbenâ zalemnâ enfüsenâ ve in lem tagfir lenâ ve terhamnâ lenekûnenne minel hâsirîn.",
     "Rabbimiz! Kendimize zulmettik. Bizi bağışlamaz ve bize merhamet etmezsen kesinlikle ziyana uğrayanlardan oluruz. (A'râf, 23)"),
    ("Anne baba için", "رَبِّ ارْحَمْهُمَا كَمَا رَبَّيَانِي صَغِيرًا",
     "Rabbirhamhümâ kemâ rabbeyânî sagîrâ.",
     "Rabbim! Onlar beni küçükken nasıl yetiştirdilerse sen de onlara öyle merhamet et. (İsrâ, 24)"),
    ("Anne baba ve müminler için", "رَبَّنَا اغْفِرْ لِي وَلِوَالِدَيَّ وَلِلْمُؤْمِنِينَ يَوْمَ يَقُومُ الْحِسَابُ",
     "Rabbenâğfir lî ve li-vâlideyye ve lil-mü'minîne yevme yekûmül-hisâb.",
     "Rabbimiz! Hesabın görüleceği gün beni, annemi babamı ve müminleri bağışla. (İbrâhîm, 41)"),
    ("Eş ve çocuklar için", "رَبَّنَا هَبْ لَنَا مِنْ أَزْوَاجِنَا وَذُرِّيَّاتِنَا قُرَّةَ أَعْيُنٍ وَاجْعَلْنَا لِلْمُتَّقِينَ إِمَامًا",
     "Rabbenâ heb lenâ min ezvâcinâ ve zürriyyâtinâ kurrate a'yünin vec'alnâ lil-müttekîne imâmâ.",
     "Rabbimiz! Eşlerimizden ve çocuklarımızdan bize göz aydınlığı ver ve bizi takvâ sahiplerine önder kıl. (Furkân, 74)"),
    ("Namaz ve soyu için", "رَبِّ اجْعَلْنِي مُقِيمَ الصَّلَاةِ وَمِنْ ذُرِّيَّتِي رَبَّنَا وَتَقَبَّلْ دُعَاءِ",
     "Rabbic'alnî mukîmas-salâti ve min zürriyyetî, rabbenâ ve tekabbel duâ.",
     "Rabbim! Beni ve soyumdan gelenleri namazı dosdoğru kılanlardan eyle. Rabbimiz! Duamı kabul et. (İbrâhîm, 40)"),
    ("Hidayette sabit kalmak için", "رَبَّنَا لَا تُزِغْ قُلُوبَنَا بَعْدَ إِذْ هَدَيْتَنَا وَهَبْ لَنَا مِنْ لَدُنْكَ رَحْمَةً إِنَّكَ أَنْتَ الْوَهَّابُ",
     "Rabbenâ lâ tüziğ kulûbenâ ba'de iz hedeytenâ ve heb lenâ min ledünke rahmeh, inneke entel-vehhâb.",
     "Rabbimiz! Bizi doğru yola ilettikten sonra kalplerimizi eğriltme; bize katından rahmet ver. Şüphesiz sen çok bağışlayansın. (Âl-i İmrân, 8)"),
    ("Kalbin dinde sabit kalması için", "يَا مُقَلِّبَ الْقُلُوبِ ثَبِّتْ قَلْبِي عَلَى دِينِكَ",
     "Yâ mukallibel-kulûb, sebbit kalbî alâ dînik.",
     "Ey kalpleri evirip çeviren Allah'ım! Kalbimi dinin üzerinde sabit kıl."),
    ("Sabır için", "رَبَّنَا أَفْرِغْ عَلَيْنَا صَبْرًا وَثَبِّتْ أَقْدَامَنَا وَانْصُرْنَا عَلَى الْقَوْمِ الْكَافِرِينَ",
     "Rabbenâ efrığ aleynâ sabran ve sebbit akdâmenâ vensurnâ alel-kavmil-kâfirîn.",
     "Rabbimiz! Üzerimize sabır yağdır, ayaklarımızı sabit kıl ve kâfirler topluluğuna karşı bize yardım et. (Bakara, 250)"),
    ("Unutma ve yanılma için", "رَبَّنَا لَا تُؤَاخِذْنَا إِنْ نَسِينَا أَوْ أَخْطَأْنَا",
     "Rabbenâ lâ tüâhiznâ in nesînâ ev ahta'nâ.",
     "Rabbimiz! Unutur veya yanılırsak bizi sorumlu tutma. (Bakara, 286)"),
    ("Sıkıntıdan kurtulmak için (Yûnus duası)", "لَا إِلَٰهَ إِلَّا أَنْتَ سُبْحَانَكَ إِنِّي كُنْتُ مِنَ الظَّالِمِينَ",
     "Lâ ilâhe illâ ente sübhâneke innî küntü minez-zâlimîn.",
     "Senden başka ilah yoktur. Seni tenzih ederim. Gerçekten ben kendine zulmedenlerden oldum. (Enbiyâ, 87)"),
    ("Allah'a dayanmak için", "حَسْبُنَا اللَّهُ وَنِعْمَ الْوَكِيلُ",
     "Hasbünallâhü ve ni'mel-vekîl.",
     "Allah bize yeter, O ne güzel vekildir. (Âl-i İmrân, 173)"),
    ("Af ve afiyet için", "اللَّهُمَّ إِنَّكَ عَفُوٌّ تُحِبُّ الْعَفْوَ فَاعْفُ عَنِّي",
     "Allâhümme inneke afüvvün tühıbbül-afve fa'fü annî.",
     "Allah'ım! Sen çok affedicisin, affı seversin; beni affet."),
    ("Dünya ve âhirette afiyet için", "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْعَفْوَ وَالْعَافِيَةَ فِي الدُّنْيَا وَالْآخِرَةِ",
     "Allâhümme innî es'elükel-afve vel-âfiyete fid-dünyâ vel-âhire.",
     "Allah'ım! Senden dünyada ve âhirette af ve afiyet isterim."),
    ("Kederden ve borçtan sığınma", "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ وَالْعَجْزِ وَالْكَسَلِ وَالْبُخْلِ وَالْجُبْنِ وَضَلَعِ الدَّيْنِ وَغَلَبَةِ الرِّجَالِ",
     "Allâhümme innî eûzü bike minel-hemmi vel-hazen, vel-aczi vel-keseli, vel-buhli vel-cübni, ve dala'id-deyni ve galebetir-ricâl.",
     "Allah'ım! Tasadan ve üzüntüden, âcizlikten ve tembellikten, cimrilikten ve korkaklıktan, borç yükünden ve insanların baskısından sana sığınırım."),
    ("Helâl rızık için", "اللَّهُمَّ اكْفِنِي بِحَلَالِكَ عَنْ حَرَامِكَ وَأَغْنِنِي بِفَضْلِكَ عَمَّنْ سِوَاكَ",
     "Allâhümmekfinî bi-helâlike an harâmik, ve agninî bi-fadlike amman sivâk.",
     "Allah'ım! Helâlinle beni haramından uzak tut ve lütfunla beni kendinden başkasına muhtaç etme."),
    ("Zikir, şükür ve güzel ibadet için", "اللَّهُمَّ أَعِنِّي عَلَى ذِكْرِكَ وَشُكْرِكَ وَحُسْنِ عِبَادَتِكَ",
     "Allâhümme eînnî alâ zikrike ve şükrike ve hüsni ibâdetik.",
     "Allah'ım! Seni anmam, sana şükretmem ve güzel ibadet etmem için bana yardım et."),
    ("Nimete şükretmek için", "رَبِّ أَوْزِعْنِي أَنْ أَشْكُرَ نِعْمَتَكَ الَّتِي أَنْعَمْتَ عَلَيَّ وَعَلَى وَالِدَيَّ وَأَنْ أَعْمَلَ صَالِحًا تَرْضَاهُ",
     "Rabbi evzi'nî en eşküre ni'metekelletî en'amte aleyye ve alâ vâlideyye ve en a'mele sâlihan terdâh.",
     "Rabbim! Bana ve annemle babama verdiğin nimete şükretmemi ve razı olacağın salih amel işlememi nasip et. (Neml, 19)"),
    ("Yağmur yağarken", "اللَّهُمَّ صَيِّبًا نَافِعًا",
     "Allâhümme sayyiben nâfi'â.", "Allah'ım! Faydalı bir yağmur ver."),
    ("Salavat", "اللَّهُمَّ صَلِّ عَلَى سَيِّدِنَا مُحَمَّدٍ وَعَلَى آلِ سَيِّدِنَا مُحَمَّدٍ",
     "Allâhümme salli alâ seyyidinâ Muhammedin ve alâ âli seyyidinâ Muhammed.",
     "Allah'ım! Efendimiz Muhammed'e ve onun âline rahmet eyle."),
    ('İman ve bağışlanma için', 'رَبَّنَا إِنَّنَا آمَنَّا فَاغْفِرْ لَنَا ذُنُوبَنَا وَقِنَا عَذَابَ النَّارِ', 'Rabbenâ innenâ âmennâ fağfir lenâ zünûbenâ ve kınâ azâben-nâr.', 'Rabbimiz! Biz inandık; günahlarımızı bağışla ve bizi ateş azabından koru. (Âl-i İmrân, 16)'),
    ('Hatalarımızın affı ve sebat için', 'رَبَّنَا اغْفِرْ لَنَا ذُنُوبَنَا وَإِسْرَافَنَا فِي أَمْرِنَا وَثَبِّتْ أَقْدَامَنَا وَانْصُرْنَا عَلَى الْقَوْمِ الْكَافِرِينَ', 'Rabbenağfir lenâ zünûbenâ ve isrâfenâ fî emrinâ ve sebbit akdâmenâ vensurnâ alel-kavmil-kâfirîn.', 'Rabbimiz! Günahlarımızı ve işimizdeki taşkınlıklarımızı bağışla, ayaklarımızı sabit kıl ve kâfirler topluluğuna karşı bize yardım et. (Âl-i İmrân, 147)'),
    ('Amellerin kabulü için', 'رَبَّنَا تَقَبَّلْ مِنَّا إِنَّكَ أَنْتَ السَّمِيعُ الْعَلِيمُ', "Rabbenâ tekabbel minnâ inneke entes-semî'ul-alîm.", 'Rabbimiz! Bizden kabul et. Şüphesiz sen işitirsin, bilirsin. (Bakara, 127)'),
    ('Teslimiyet ve nesil için', 'رَبَّنَا وَاجْعَلْنَا مُسْلِمَيْنِ لَكَ وَمِنْ ذُرِّيَّتِنَا أُمَّةً مُسْلِمَةً لَكَ', "Rabbenâ vec'alnâ müslimeyni leke ve min zürriyyetinâ ümmeten müslimeten lek.", 'Rabbimiz! Bizi sana teslim olanlardan kıl, soyumuzdan da sana teslim olan bir ümmet çıkar. (Bakara, 128)'),
    ('Ağır yüklerden korunmak için', 'رَبَّنَا وَلَا تَحْمِلْ عَلَيْنَا إِصْرًا كَمَا حَمَلْتَهُ عَلَى الَّذِينَ مِنْ قَبْلِنَا', 'Rabbenâ ve lâ tahmil aleynâ ısran kemâ hameltehû alellezîne min kablinâ.', 'Rabbimiz! Bizden öncekilere yüklediğin gibi bize de ağır yük yükleme. (Bakara, 286)'),
    ('Güç yetmeyeni yüklememesi için', 'رَبَّنَا وَلَا تُحَمِّلْنَا مَا لَا طَاقَةَ لَنَا بِهِ وَاعْفُ عَنَّا وَاغْفِرْ لَنَا وَارْحَمْنَا أَنْتَ مَوْلَانَا', "Rabbenâ ve lâ tühammilnâ mâ lâ tâkate lenâ bih, va'fü annâ vağfir lenâ verhamnâ, ente mevlânâ.", 'Rabbimiz! Gücümüzün yetmeyeceği şeyi bize yükleme; bizi affet, bağışla, bize merhamet et. Sen bizim efendimizsin. (Bakara, 286)'),
    ('Kötülüklerin örtülmesi için', 'رَبَّنَا فَاغْفِرْ لَنَا ذُنُوبَنَا وَكَفِّرْ عَنَّا سَيِّئَاتِنَا وَتَوَفَّنَا مَعَ الْأَبْرَارِ', "Rabbenâ fağfir lenâ zünûbenâ ve keffir annâ seyyiâtinâ ve teveffenâ me'al-ebrâr.", 'Rabbimiz! Günahlarımızı bağışla, kötülüklerimizi ört ve canımızı iyilerle beraber al. (Âl-i İmrân, 193)'),
    ('İnanıp şahitlerle olmak için', 'رَبَّنَا آمَنَّا بِمَا أَنْزَلْتَ وَاتَّبَعْنَا الرَّسُولَ فَاكْتُبْنَا مَعَ الشَّاهِدِينَ', "Rabbenâ âmennâ bimâ enzelte vettebe'nâr-resûle fektübnâ me'aş-şâhidîn.", 'Rabbimiz! İndirdiğine inandık ve elçiye uyduk; bizi şahitlerle beraber yaz. (Âl-i İmrân, 53)'),
    ('Müslüman olarak ölmek için', 'رَبَّنَا أَفْرِغْ عَلَيْنَا صَبْرًا وَتَوَفَّنَا مُسْلِمِينَ', 'Rabbenâ efrığ aleynâ sabran ve teveffenâ müslimîn.', "Rabbimiz! Üzerimize sabır yağdır ve bizi Müslüman olarak vefat ettir. (A'râf, 126)"),
    ('İyilerle birlikte olmak için', 'تَوَفَّنِي مُسْلِمًا وَأَلْحِقْنِي بِالصَّالِحِينَ', 'Teveffenî müslimen ve elhıknî bis-sâlihîn.', 'Beni Müslüman olarak öldür ve beni salihlere kat. (Yûsuf, 101)'),
    ('Zalimlerin fitnesinden korunmak için', 'رَبَّنَا لَا تَجْعَلْنَا فِتْنَةً لِلْقَوْمِ الظَّالِمِينَ وَنَجِّنَا بِرَحْمَتِكَ مِنَ الْقَوْمِ الْكَافِرِينَ', "Rabbenâ lâ tec'alnâ fitneten lil-kavmiz-zâlimîn ve necginâ bi-rahmetike minel-kavmil-kâfirîn.", 'Rabbimiz! Bizi zalimler topluluğuna fitne yapma ve rahmetinle bizi kâfirler topluluğundan kurtar. (Yûnus, 85-86)'),
    ('Bilmediğimiz şeyi istemekten korunmak için', 'رَبِّ إِنِّي أَعُوذُ بِكَ أَنْ أَسْأَلَكَ مَا لَيْسَ لِي بِهِ عِلْمٌ وَإِلَّا تَغْفِرْ لِي وَتَرْحَمْنِي أَكُنْ مِنَ الْخَاسِرِينَ', "Rabbi innî eûzü bike en es'eleke mâ leyse lî bihî ılm, ve illâ tağfir lî ve terhamnî ekün minel-hâsirîn.", 'Rabbim! Hakkında bilgim olmayan şeyi senden istemekten sana sığınırım. Beni bağışlamaz ve bana merhamet etmezsen ziyana uğrayanlardan olurum. (Hûd, 47)'),
    ('Rahmet ve doğruluk için', 'رَبَّنَا آتِنَا مِنْ لَدُنْكَ رَحْمَةً وَهَيِّئْ لَنَا مِنْ أَمْرِنَا رَشَدًا', "Rabbenâ âtinâ min ledünke rahmeten ve heyyi' lenâ min emrinâ raşedâ.", 'Rabbimiz! Bize katından rahmet ver ve işimizde bize doğruyu kolaylaştır. (Kehf, 10)'),
    ('Merhamet ve bağışlanma için', 'رَبِّ اغْفِرْ وَارْحَمْ وَأَنْتَ خَيْرُ الرَّاحِمِينَ', 'Rabbiğfir verham ve ente hayrur-râhimîn.', "Rabbim! Bağışla, merhamet et; sen merhametlilerin en hayırlısısın. (Mü'minûn, 118)"),
    ('Şeytanın vesvesesinden korunmak için', 'رَبِّ أَعُوذُ بِكَ مِنْ هَمَزَاتِ الشَّيَاطِينِ وَأَعُوذُ بِكَ رَبِّ أَنْ يَحْضُرُونِ', 'Rabbi eûzü bike min hemezâtiş-şeyâtîn, ve eûzü bike rabbi en yahdurûn.', "Rabbim! Şeytanların kışkırtmalarından sana sığınırım; yanımda bulunmalarından da sana sığınırım. (Mü'minûn, 97-98)"),
    ('Cehennem azabından korunmak için', 'رَبَّنَا اصْرِفْ عَنَّا عَذَابَ جَهَنَّمَ إِنَّ عَذَابَهَا كَانَ غَرَامًا', 'Rabbenasrif annâ azâbe cehenneme inne azâbehâ kâne garâmâ.', 'Rabbimiz! Cehennem azabını bizden uzaklaştır; onun azabı kesintisiz bir helâktir. (Furkân, 65)'),
    ('Hikmet ve salihlerle olmak için', 'رَبِّ هَبْ لِي حُكْمًا وَأَلْحِقْنِي بِالصَّالِحِينَ', 'Rabbi heb lî hükmen ve elhıknî bis-sâlihîn.', 'Rabbim! Bana hikmet ver ve beni salihlere kat. (Şuarâ, 83)'),
    ('Hatadan sonra tevbe için', 'رَبِّ إِنِّي ظَلَمْتُ نَفْسِي فَاغْفِرْ لِي', 'Rabbi innî zalemtü nefsî fağfir lî.', 'Rabbim! Ben kendime zulmettim, beni bağışla. (Kasas, 16)'),
    ('Bozguncuklara karşı yardım için', 'رَبِّ انْصُرْنِي عَلَى الْقَوْمِ الْمُفْسِدِينَ', 'Rabbinsurnî alel-kavmil-müfsidîn.', 'Rabbim! Bozguncular topluluğuna karşı bana yardım et. (Ankebût, 30)'),
    ('Çocukların salih olması için', 'رَبِّ أَصْلِحْ لِي فِي ذُرِّيَّتِي إِنِّي تُبْتُ إِلَيْكَ وَإِنِّي مِنَ الْمُسْلِمِينَ', 'Rabbi aslıh lî fî zürriyyetî innî tübtü ileyke ve innî minel-müslimîn.', 'Rabbim! Çocuklarımı benim için salih kıl. Ben sana tevbe ettim ve Müslümanlardanım. (Ahkâf, 15)'),
    ('Kardeşlik ve kalp temizliği için', 'رَبَّنَا اغْفِرْ لَنَا وَلِإِخْوَانِنَا الَّذِينَ سَبَقُونَا بِالْإِيمَانِ وَلَا تَجْعَلْ فِي قُلُوبِنَا غِلًّا لِلَّذِينَ آمَنُوا رَبَّنَا إِنَّكَ رَءُوفٌ رَحِيمٌ', "Rabbenağfir lenâ ve li-ihvâninellezîne sebekûnâ bil-îmân ve lâ tec'al fî kulûbinâ gıllen lillezîne âmenû, rabbenâ inneke raûfün rahîm.", 'Rabbimiz! Bizi ve bizden önce iman etmiş kardeşlerimizi bağışla; kalplerimizde inananlara karşı kin bırakma. Rabbimiz! Sen çok şefkatli ve çok merhametlisin. (Haşr, 10)'),
    ('İnkârcılara fitne olmamak için', 'رَبَّنَا لَا تَجْعَلْنَا فِتْنَةً لِلَّذِينَ كَفَرُوا وَاغْفِرْ لَنَا رَبَّنَا إِنَّكَ أَنْتَ الْعَزِيزُ الْحَكِيمُ', "Rabbenâ lâ tec'alnâ fitneten lillezîne keferû vağfir lenâ rabbenâ inneke entel-azîzül-hakîm.", 'Rabbimiz! Bizi kâfirlere fitne yapma ve bizi bağışla. Şüphesiz sen güçlüsün, hikmet sahibisin. (Mümtehine, 5)'),
    ('Nûrun tamamlanması için', 'رَبَّنَا أَتْمِمْ لَنَا نُورَنَا وَاغْفِرْ لَنَا إِنَّكَ عَلَىٰ كُلِّ شَيْءٍ قَدِيرٌ', "Rabbenâ etmim lenâ nûrenâ vağfir lenâ inneke alâ külli şey'in kadîr.", 'Rabbimiz! Nûrumuzu tamamla ve bizi bağışla. Sen her şeye kadirsin. (Tahrîm, 8)'),
    ('Aile ve müminler için bağışlanma', 'رَبِّ اغْفِرْ لِي وَلِوَالِدَيَّ وَلِمَنْ دَخَلَ بَيْتِيَ مُؤْمِنًا وَلِلْمُؤْمِنِينَ وَالْمُؤْمِنَاتِ', "Rabbiğfir lî ve li-vâlideyye ve li-men dehale beytiye mü'minen ve lil-mü'minîne vel-mü'minât.", 'Rabbim! Beni, annemi babamı, evime mümin olarak girenleri ve mümin erkekleri ve kadınları bağışla. (Nûh, 28)'),
    ("Yalnız Allah'a kulluk ve doğru yol", 'إِيَّاكَ نَعْبُدُ وَإِيَّاكَ نَسْتَعِينُ اهْدِنَا الصِّرَاطَ الْمُسْتَقِيمَ', "İyyâke na'büdü ve iyyâke nestaîn. İhdinas-sırâtal-müstakîm.", 'Yalnız sana ibadet eder, yalnız senden yardım dileriz. Bizi doğru yola ilet. (Fâtiha, 5-6)'),
    ('Konuşmanın kolaylaşması için', 'وَاحْلُلْ عُقْدَةً مِنْ لِسَانِي يَفْقَهُوا قَوْلِي', 'Vahlül ukdeten min lisânî yefkahû kavlî.', 'Dilimdeki düğümü çöz ki sözümü anlasınlar. (Tâhâ, 27-28)'),
    ('Yalnızlıktan ve nesilsizlikten sığınma', 'رَبِّ لَا تَذَرْنِي فَرْدًا وَأَنْتَ خَيْرُ الْوَارِثِينَ', 'Rabbi lâ tezernî ferden ve ente hayrul-vârisîn.', 'Rabbim! Beni yalnız bırakma; sen varislerin en hayırlısısın. (Enbiyâ, 89)'),
    ('Girişin ve çıkışın hayırlı olması için', 'رَبِّ أَدْخِلْنِي مُدْخَلَ صِدْقٍ وَأَخْرِجْنِي مُخْرَجَ صِدْقٍ وَاجْعَلْ لِي مِنْ لَدُنْكَ سُلْطَانًا نَصِيرًا', "Rabbi edhilnî müdhale sıdkın ve ahricnî muhrace sıdkın vec'al lî min ledünke sultânen nasîrâ.", 'Rabbim! Beni doğru bir girişle girdir, doğru bir çıkışla çıkar ve katından bana yardımcı bir güç ver. (İsrâ, 80)'),
    ('Uyumadan önce (kıyamet günü için)', 'اللَّهُمَّ قِنِي عَذَابَكَ يَوْمَ تَبْعَثُ عِبَادَكَ', "Allâhümme kınî azâbeke yevme teb'asü ibâdek.", "Allah'ım! Kullarını dirilteceğin gün beni azabından koru."),
    ('Akşam dualarından', 'اللَّهُمَّ بِكَ أَمْسَيْنَا وَبِكَ أَصْبَحْنَا وَبِكَ نَحْيَا وَبِكَ نَمُوتُ وَإِلَيْكَ الْمَصِيرُ', 'Allâhümme bike emseynâ ve bike asbahnâ ve bike nahyâ ve bike nemûtü ve ileykel-masîr.', "Allah'ım! Seninle akşamladık, seninle sabahladık; seninle yaşar, seninle ölürüz. Dönüş sanadır."),
    ('Ezandan sonra', 'اللَّهُمَّ رَبَّ هَذِهِ الدَّعْوَةِ التَّامَّةِ وَالصَّلَاةِ الْقَائِمَةِ آتِ مُحَمَّدًا الْوَسِيلَةَ وَالْفَضِيلَةَ وَابْعَثْهُ مَقَامًا مَحْمُودًا الَّذِي وَعَدْتَهُ', "Allâhümme rabbe hâzihid-da'vetit-tâmmeti ves-salâtil-kâimeti âti Muhammeden el-vesîlete vel-fadîleh, veb'ashü makâmen mahmûdenillezî veadtehû.", "Ey bu eksiksiz çağrının ve kılınacak namazın Rabbi Allah'ım! Muhammed'e vesîleyi ve fazîleti ver ve onu vaat ettiğin Makâm-ı Mahmûd'a ulaştır."),
    ('Abdestten sonra (şehadet)', 'أَشْهَدُ أَنْ لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ وَأَشْهَدُ أَنَّ مُحَمَّدًا عَبْدُهُ وَرَسُولُهُ', 'Eşhedü en lâ ilâhe illallâhü vahdehû lâ şerîke leh, ve eşhedü enne Muhammeden abdühû ve resûlüh.', "Allah'tan başka ilah olmadığına, O'nun tek ve ortağı olmadığına, Muhammed'in O'nun kulu ve elçisi olduğuna şahitlik ederim."),
    ('Abdestten sonra (temizlenenlerden olmak)', 'اللَّهُمَّ اجْعَلْنِي مِنَ التَّوَّابِينَ وَاجْعَلْنِي مِنَ الْمُتَطَهِّرِينَ', "Allâhümmec'alnî minet-tevvâbîne vec'alnî minel-mütetahhirîn.", "Allah'ım! Beni çok tevbe edenlerden ve çok temizlenenlerden kıl."),
    ('Rükûda', 'سُبْحَانَ رَبِّيَ الْعَظِيمِ', 'Sübhâne rabbiyel-azîm.', 'Yüce Rabbimi her türlü eksiklikten tenzih ederim.'),
    ('Secdede', 'سُبْحَانَ رَبِّيَ الْأَعْلَىٰ', "Sübhâne rabbiyel-a'lâ.", 'Çok yüce Rabbimi her türlü eksiklikten tenzih ederim.'),
    ('Rükûdan kalkarken', 'سَمِعَ اللَّهُ لِمَنْ حَمِدَهُ رَبَّنَا لَكَ الْحَمْدُ', 'Semiallâhü limen hamideh, rabbenâ lekel-hamd.', 'Allah, kendisine hamd edeni işitir. Rabbimiz! Hamd sanadır.'),
    ('İki secde arasında', 'رَبِّ اغْفِرْ لِي', 'Rabbiğfir lî.', 'Rabbim! Beni bağışla.'),
    ('Namazdan sonra', 'اللَّهُمَّ أَنْتَ السَّلَامُ وَمِنْكَ السَّلَامُ تَبَارَكْتَ يَا ذَا الْجَلَالِ وَالْإِكْرَامِ', 'Allâhümme entes-selâm ve minkes-selâm, tebârekte yâ zel-celâli vel-ikrâm.', "Allah'ım! Sen selâmsın, selâm sendendir. Ey celâl ve ikram sahibi, sen ne yücesin."),
    ('Evlenenlere', 'بَارَكَ اللَّهُ لَكَ وَبَارَكَ عَلَيْكَ وَجَمَعَ بَيْنَكُمَا فِي خَيْرٍ', 'Bârakallâhü leke ve bâreke aleyke ve cemea beynekümâ fî hayr.', 'Allah sana mübarek kılsın, üzerine bereket versin ve ikinizi hayır üzere bir araya getirsin.'),
    ('Hapşırınca', 'الْحَمْدُ لِلَّهِ', 'Elhamdülillâh.', "Hamd Allah'a mahsustur."),
    ('Hapşıranı duyunca', 'يَرْحَمُكَ اللَّهُ', 'Yerhamükellâh.', 'Allah sana merhamet etsin.'),
    ('İyilik edene', 'جَزَاكَ اللَّهُ خَيْرًا', 'Cezâkellâhü hayrâ.', 'Allah seni hayırla mükâfatlandırsın.'),
    ('Selamlaşırken', 'السَّلَامُ عَلَيْكُمْ وَرَحْمَةُ اللَّهِ وَبَرَكَاتُهُ', 'Esselâmü aleyküm ve rahmetullâhi ve berekâtüh.', "Allah'ın selâmı, rahmeti ve bereketi üzerinize olsun."),
    ('Yeni ayı görünce', 'اللَّهُمَّ أَهِلَّهُ عَلَيْنَا بِالْأَمْنِ وَالْإِيمَانِ وَالسَّلَامَةِ وَالْإِسْلَامِ رَبِّي وَرَبُّكَ اللَّهُ', 'Allâhümme ehillehû aleynâ bil-emni vel-îmâni ves-selâmeti vel-islâm, rabbî ve rabbükellâh.', "Allah'ım! Bu ayı bize güven, iman, selâmet ve İslâm ile getir. Benim de senin de Rabbin Allah'tır."),
    ('Orucu açarken', 'اللَّهُمَّ لَكَ صُمْتُ وَبِكَ آمَنْتُ وَعَلَيْكَ تَوَكَّلْتُ وَعَلَىٰ رِزْقِكَ أَفْطَرْتُ', 'Allâhümme leke sumtü ve bike âmentü ve aleyke tevekkeltü ve alâ rızkıke eftartü.', "Allah'ım! Senin için oruç tuttum, sana inandım, sana güvendim ve senin rızkınla orucumu açtım."),
    ('Orucu açtıktan sonra', 'ذَهَبَ الظَّمَأُ وَابْتَلَّتِ الْعُرُوقُ وَثَبَتَ الْأَجْرُ إِنْ شَاءَ اللَّهُ', 'Zehebez-zameü vebtelletil-urûku ve sebetel-ecru inşâallâh.', 'Susuzluk gitti, damarlar ıslandı, inşallah sevap da kesinleşti.'),
    ('Öfkelenince', 'أَعُوذُ بِاللَّهِ مِنَ الشَّيْطَانِ الرَّجِيمِ', 'Eûzü billâhi mineş-şeytânir-racîm.', "Kovulmuş şeytandan Allah'a sığınırım."),
    ('Faydalı ilim için', 'اللَّهُمَّ انْفَعْنِي بِمَا عَلَّمْتَنِي وَعَلِّمْنِي مَا يَنْفَعُنِي وَزِدْنِي عِلْمًا', "Allâhümmenfa'nî bimâ allemtenî ve allimnî mâ yenfeunî ve zidnî ilmâ.", "Allah'ım! Bana öğrettiğinle beni faydalandır, bana faydalı olanı öğret ve ilmimi artır."),
    ('İşlerin kolaylaşması için', 'اللَّهُمَّ لَا سَهْلَ إِلَّا مَا جَعَلْتَهُ سَهْلًا وَأَنْتَ تَجْعَلُ الْحَزْنَ إِذَا شِئْتَ سَهْلًا', "Allâhümme lâ sehle illâ mâ cealtehû sehlâ, ve ente tec'alül-hazne izâ şi'te sehlâ.", "Allah'ım! Senin kolay kıldığından başka kolay yoktur. Sen dilersen zor olanı kolay kılarsın."),
    ('Yolculuğa çıkarken', 'اللَّهُمَّ إِنَّا نَسْأَلُكَ فِي سَفَرِنَا هَذَا الْبِرَّ وَالتَّقْوَىٰ وَمِنَ الْعَمَلِ مَا تَرْضَىٰ', "Allâhümme innâ nes'elüke fî seferinâ hâzâl-birre vet-takvâ ve minel-ameli mâ terdâ.", "Allah'ım! Bu yolculuğumuzda senden iyilik, takvâ ve razı olacağın ameller isteriz."),
    ('Hastayı ziyaret ederken', 'لَا بَأْسَ طَهُورٌ إِنْ شَاءَ اللَّهُ', "Lâ be's, tahûrun inşâallâh.", 'Zararı yok, inşallah (bu hastalık günahlara) temizliktir.'),
    ('Hamd için', 'اللَّهُمَّ لَكَ الْحَمْدُ كَمَا يَنْبَغِي لِجَلَالِ وَجْهِكَ وَعَظِيمِ سُلْطَانِكَ', 'Allâhümme lekel-hamdü kemâ yenbeği li-celâli vechike ve azîmi sultânik.', "Allah'ım! Zâtının celâline ve saltanatının büyüklüğüne yaraşır şekilde hamd sanadır."),
    ('Yağmurdan sonra', 'مُطِرْنَا بِفَضْلِ اللَّهِ وَرَحْمَتِهِ', 'Mutırnâ bi-fadlillâhi ve rahmetih.', "Allah'ın lütfu ve rahmetiyle yağmura kavuştuk."),
    ('Yemek ikram edene', 'اللَّهُمَّ بَارِكْ لَهُمْ فِيمَا رَزَقْتَهُمْ وَاغْفِرْ لَهُمْ وَارْحَمْهُمْ', 'Allâhümme bârik lehüm fîmâ razaktehüm, vağfir lehüm verhamhüm.', "Allah'ım! Onlara rızık verdiğin şeyde bereket ver, onları bağışla ve onlara merhamet et."),
    ('Kabir ziyaretinde', 'السَّلَامُ عَلَيْكُمْ أَهْلَ الدِّيَارِ مِنَ الْمُؤْمِنِينَ وَالْمُسْلِمِينَ وَإِنَّا إِنْ شَاءَ اللَّهُ بِكُمْ لَاحِقُونَ', "Esselâmü aleyküm ehled-diyâri minel-mü'minîne vel-müslimîn, ve innâ inşâallâhü bikum lâhikûn.", 'Ey bu diyarın mümin ve Müslüman halkı! Selâm üzerinize olsun. Biz de inşallah size kavuşacağız.'),
    ('Cenaze duası', 'اللَّهُمَّ اغْفِرْ لِحَيِّنَا وَمَيِّتِنَا وَشَاهِدِنَا وَغَائِبِنَا وَصَغِيرِنَا وَكَبِيرِنَا وَذَكَرِنَا وَأُنْثَانَا', 'Allâhümmeğfir li-hayyinâ ve meyyitinâ ve şâhidinâ ve gâibinâ ve sağîrinâ ve kebîrinâ ve zekerinâ ve ünsânâ.', "Allah'ım! Dirimizi, ölümüzü, hazır olanımızı, olmayanımızı, küçüğümüzü, büyüğümüzü, erkeğimizi ve kadınımızı bağışla."),
    ('Cennet ve cehennemden sığınma', 'اللَّهُمَّ إِنِّي أَسْأَلُكَ الْجَنَّةَ وَأَعُوذُ بِكَ مِنَ النَّارِ', "Allâhümme innî es'elükel-cenneh, ve eûzü bike minen-nâr.", "Allah'ım! Senden cenneti isterim, ateşten sana sığınırım."),
    ('Güzel ahlâk için', 'اللَّهُمَّ اهْدِنِي لِأَحْسَنِ الْأَخْلَاقِ لَا يَهْدِي لِأَحْسَنِهَا إِلَّا أَنْتَ', 'Allâhümmehdinî li-ahsenil-ahlâk, lâ yehdî li-ahsenihâ illâ ente.', "Allah'ım! Beni en güzel ahlâka ilet; ona senden başkası iletemez."),
    ('Faydasız ilimden sığınma', 'اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنْ عِلْمٍ لَا يَنْفَعُ وَمِنْ قَلْبٍ لَا يَخْشَعُ وَمِنْ نَفْسٍ لَا تَشْبَعُ وَمِنْ دَعْوَةٍ لَا يُسْتَجَابُ لَهَا', "Allâhümme innî eûzü bike min ılmin lâ yenfeu, ve min kalbin lâ yahşeu, ve min nefsin lâ teşbeu, ve min da'vetin lâ yustecâbü lehâ.", "Allah'ım! Fayda vermeyen ilimden, huşû duymayan kalpten, doymayan nefisten ve kabul olunmayan duadan sana sığınırım."),
    ('Sağlık için', 'اللَّهُمَّ عَافِنِي فِي بَدَنِي اللَّهُمَّ عَافِنِي فِي سَمْعِي اللَّهُمَّ عَافِنِي فِي بَصَرِي', "Allâhümme âfinî fî bedenî, Allâhümme âfinî fî sem'î, Allâhümme âfinî fî basarî.", "Allah'ım! Bedenime, kulağıma ve gözüme sağlık ver."),
    ('Nazardan ve zararlılardan korunmak için', 'أَعُوذُ بِكَلِمَاتِ اللَّهِ التَّامَّةِ مِنْ كُلِّ شَيْطَانٍ وَهَامَّةٍ وَمِنْ كُلِّ عَيْنٍ لَامَّةٍ', 'Eûzü bi-kelimâtillâhit-tâmmeti min külli şeytânin ve hâmmetin ve min külli aynin lâmmeh.', "Her şeytandan, zararlı hayvandan ve her nazar edici gözden Allah'ın eksiksiz kelimelerine sığınırım."),
    ('Düşmanın şerrinden korunmak için', 'اللَّهُمَّ إِنَّا نَجْعَلُكَ فِي نُحُورِهِمْ وَنَعُوذُ بِكَ مِنْ شُرُورِهِمْ', "Allâhümme innâ nec'alüke fî nühûrihim ve neûzü bike min şürûrihim.", "Allah'ım! Seni onların karşısına koyuyor, şerlerinden sana sığınıyoruz."),
]

# ---------- Umre ----------
UMRE_ADIMLAR = [
    ("İhram", "Miykat sınırına gelmeden ya da orada boy abdesti alınır, erkekler dikişsiz iki parça ihram giyer, kadınlar normal İslami kıyafetlerini giyer. İki rekât ihram namazı kılınır ve umre niyeti yapılır."),
    ("Niyet ve Telbiye", "Umre niyeti edilir, ardından telbiye getirilir. Telbiye, Mescid-i Haram'a girene kadar sık sık tekrarlanır."),
    ("Tavaf", "Hacer-i Esved hizasından başlayarak Kâbe'nin etrafında, Kâbe sol tarafta kalacak şekilde 7 şavt dönülür. Erkekler ilk üç şavtta omuzlarını açar ve hızlı yürür (remel), kalan dört şavtta normal yürür."),
    ("Tavaf namazı", "Tavaf bitince, mümkünse Makam-ı İbrahim'in gerisinde (kalabalıksa uygun bir yerde) iki rekât tavaf namazı kılınır."),
    ("Zemzem", "Doyuncaya kadar zemzem içilir ve dua edilir."),
    ("Sa'y", "Safa tepesinden başlayıp Merve'de biten 7 gidiş-geliş yapılır. Yeşil işaretli bölümde erkekler hızlı yürür."),
    ("Tıraş", "Erkekler saçlarını kısaltır veya tamamen kazıtır; kadınlar saçlarının ucundan bir parmak ucu kadarını keser. Böylece umre tamamlanır ve ihramdan çıkılır."),
]

TELBIYE = (
    "لَبَّيْكَ اللَّهُمَّ لَبَّيْكَ لَبَّيْكَ لَا شَرِيكَ لَكَ لَبَّيْكَ إِنَّ الْحَمْدَ وَالنِّعْمَةَ لَكَ وَالْمُلْكَ لَا شَرِيكَ لَكَ",
    "Lebbeyk, Allâhümme lebbeyk. Lebbeyke lâ şerîke leke lebbeyk. İnne'l-hamde ve'n-ni'mete leke ve'l-mülk. Lâ şerîke lek.",
    "Buyur Allah'ım, emrine hazırım. Emrine hazırım, ortağın yoktur. Hamd de nimet de mülk de senindir. Senin ortağın yoktur.",
)

UMRE_NIYET = (
    "اللَّهُمَّ إِنِّي أُرِيدُ الْعُمْرَةَ فَيَسِّرْهَا لِي وَتَقَبَّلْهَا مِنِّي",
    "Allâhümme innî ürîdül-umrate fe yessirhâ lî ve tekabbelhâ minnî.",
    "Allah'ım! Umre yapmak istiyorum. Onu bana kolaylaştır ve benden kabul buyur.",
)

# Tavaf duaları: Diyanet Hac İlmihali'ndeki düzene göre. Kitapta her şavt için ayrı bir dua yoktur;
# her şavtın başında aynı dua okunur, ayrıca Kâbe kapısı hizasında ve Rükn-i Yemânî ile Hacer-i Esved arasında birer dua vardır.
TAVAF_DUALARI = [
    ("Hacer-i Esved'i selamlarken (her şavtın başında)", "بِسْمِ اللَّهِ وَاللَّهُ أَكْبَرُ",
     "Bismillâhi vallâhü ekber.", "Allah'ın adıyla. Allah en büyüktür. Kalabalık değilse Hacer-i Esved öpülür, kalabalıksa eliyle işaret edilip eller öpülür."),
    ("Her şavtın başında okunan dua", "سُبْحَانَ اللَّهِ وَالْحَمْدُ لِلَّهِ وَلَا إِلَٰهَ إِلَّا اللَّهُ وَاللَّهُ أَكْبَرُ وَلَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ. اللَّهُمَّ إِيمَانًا بِكَ وَتَصْدِيقًا بِكِتَابِكَ وَوَفَاءً بِعَهْدِكَ وَاتِّبَاعًا لِسُنَّةِ نَبِيِّكَ مُحَمَّدٍ صَلَّى اللَّهُ عَلَيْهِ وَسَلَّمَ",
     "Sübhânallâhi vel-hamdü lillâhi ve lâ ilâhe illallâhü vallâhü ekber ve lâ havle ve lâ kuvvete illâ billâh. Allâhümme îmânen bike ve tasdîkan bi-kitâbike ve vefâen bi-ahdike ve ittibâen li-sünneti nebiyyike Muhammedin sallallâhü aleyhi ve sellem.",
     "Allah'ı eksikliklerden uzak tutarım. Hamd Allah'a mahsustur. Allah'tan başka ilah yoktur. Allah en büyüktür. Güç ve kuvvet ancak Allah'ladır. Allah'ım! Sana iman ederek, kitabını doğrulayarak, sana verdiğim sözü yerine getirerek ve peygamberin Muhammed'in sünnetine uyarak (tavaf ediyorum)."),
    ("Remel yapılan ilk üç şavtta (erkekler)", "اللَّهُمَّ اجْعَلْهَا عُمْرَةً مَبْرُورَةً وَسَعْيًا مَشْكُورًا وَذَنْبًا مَغْفُورًا",
     "Allâhümmec'alhâ umraten mebrûraten ve sa'yen meşkûran ve zenben mağfûran.",
     "Allah'ım! Bunu makbul bir umre, şükredilmiş bir çaba ve bağışlanmış bir günah eyle. (Hac tavafında “umraten mebrûraten” yerine “haccen mebrûran” denir.)"),
    ("Kâbe'nin kapısı hizasında", "اللَّهُمَّ إِنَّ الْبَيْتَ بَيْتُكَ وَالْحَرَمَ حَرَمُكَ وَالْأَمْنَ أَمْنُكَ وَهَذَا مَقَامُ الْعَائِذِ بِكَ مِنَ النَّارِ",
     "Allâhümme innel-beyte beytüke vel-harame haramüke vel-emne emnüke ve hâzâ mekâmül-âizi bike minen-nâr.",
     "Allah'ım! Bu ev senin evin, bu harem senin haremin, güvenlik senin güvenliğindir. Burası, ateşten sana sığınanın makamıdır."),
    ("Rükn-i Yemânî ile Hacer-i Esved arasında (her şavtta)", "رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ",
     "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr.",
     "Rabbimiz! Bize dünyada da iyilik ver, âhirette de iyilik ver ve bizi ateş azabından koru. (Bakara, 201)"),
    ("Zemzem içerken", "اللَّهُمَّ إِنِّي أَسْأَلُكَ عِلْمًا نَافِعًا وَرِزْقًا وَاسِعًا وَشِفَاءً مِنْ كُلِّ دَاءٍ",
     "Allâhümme innî es'elüke ilmen nâfi'an ve rızkan vâsi'an ve şifâen min külli dâ'.",
     "Allah'ım! Senden faydalı ilim, bol rızık ve her dertten şifa isterim."),
]

# Her şavtta okunacakların indeksleri (TAVAF_DUALARI). Remel yalnız ilk üç şavtta ve yalnız erkekler için.
TAVAF_SAVT = [
    {"savt": n, "ad": f"{n}. şavt", "dualar": [0, 1] + ([2] if n <= 3 else []) + [3, 4],
     "not": ("Hacer-i Esved hizasından başla. Erkekler omuzlarını açık tutar ve hızlı adımlarla yürür (remel)." if n <= 3 else
             "Hacer-i Esved hizasından başla. Bu şavttan itibaren herkes normal yürür." if n < 7 else
             "Son şavt. Hacer-i Esved'i selamlayıp tavafı bitir. Ardından iki rekât tavaf namazı kıl ve zemzem iç.")}
    for n in range(1, 8)
]

TAVAF_NOT = (
    "Bu düzen Diyanet Hac İlmihali'ne göre hazırlandı. Kitapta tavafın her şavtı için ayrı bir dua yazılmamıştır: "
    "her şavtın başında aynı dua okunur, kapı hizasında ve Rükn-i Yemânî ile Hacer-i Esved arasında özel dualar vardır. "
    "Bunların dışında bildiğiniz dua, tekbir, tehlil ya da Kur'an okuyabilirsiniz. Kaynak: Diyanet Hac İlmihali (DİB Yayınları)."
)

SAY_DUALARI = [
    ("Safa'ya yaklaşırken (Bakara, 158)", "إِنَّ الصَّفَا وَالْمَرْوَةَ مِنْ شَعَائِرِ اللَّهِ",
     "İnnes-Safâ vel-Mervete min şeâirillâh.", "Safa ile Merve Allah'ın şiarlarındandır."),
    ("Sa'ye başlarken", "أَبْدَأُ بِمَا بَدَأَ اللَّهُ بِهِ",
     "Ebdeü bimâ bede'allâhü bih.", "Allah'ın başladığı yerden (Safa'dan) başlıyorum."),
    ("Safa ve Merve'de kıbleye dönüp, el kaldırarak (tekbir, tehlil ve dua)",
     "اللَّهُ أَكْبَرُ اللَّهُ أَكْبَرُ اللَّهُ أَكْبَرُ، لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَىٰ كُلِّ شَيْءٍ قَدِيرٌ. لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ أَنْجَزَ وَعْدَهُ وَنَصَرَ عَبْدَهُ وَهَزَمَ الْأَحْزَابَ وَحْدَهُ",
     "Allâhü ekber, Allâhü ekber, Allâhü ekber. Lâ ilâhe illallâhü vahdehû lâ şerîke leh, lehü'l-mülkü ve lehü'l-hamdü ve hüve alâ külli şey'in kadîr. Lâ ilâhe illallâhü vahdeh, enceze va'dehû ve nasara abdehû ve hezemel-ahzâbe vahdeh.",
     "Allah en büyüktür (3 defa). Allah'tan başka ilah yoktur; tektir, ortağı yoktur. Mülk O'nundur, hamd O'nadır, O her şeye kadirdir. Allah'tan başka ilah yoktur; sözünü yerine getirdi, kuluna yardım etti ve düşman birliklerini tek başına bozguna uğrattı. (Ardından dilediğin duayı et. Bu söz üç kez tekrarlanır.)"),
    ("Yeşil işaretli bölümde (erkekler hızlı yürür)", "رَبِّ اغْفِرْ وَارْحَمْ إِنَّكَ أَنْتَ الْأَعَزُّ الْأَكْرَمُ",
     "Rabbiğfir verham inneke entel a'azzül ekrem.",
     "Rabbim! Bağışla ve merhamet et. Sen şüphesiz en güçlü ve en cömert olansın."),
]

# 7 şavt: tek sayılar Safa'dan Merve'ye, çift sayılar Merve'den Safa'ya. Sa'y Safa'da başlar, Merve'de biter.
SAY_SAVT = [
    {"savt": n, "ad": f"{n}. şavt",
     "yol": "Safa → Merve" if n % 2 else "Merve → Safa",
     "dualar": [0, 1, 2, 3] if n == 1 else [2, 3],
     "not": ("Safa'ya çık, Kâbe'ye yönel; niyet et, ardından tekbir, tehlil ve dua et. Sonra Merve'ye yürü; yeşil işaretli yerde erkekler hızlı yürür." if n == 1 else
             "Merve'de kıbleye dönüp tekbir, tehlil ve dua et. Sonra Safa'ya yürü; yeşil işaretli yerde erkekler hızlı yürür." if n % 2 == 0 and n < 7 else
             "Safa'da kıbleye dönüp tekbir, tehlil ve dua et. Sonra Merve'ye yürü; yeşil işaretli yerde erkekler hızlı yürür." if n % 2 == 1 and n < 7 else
             "Son şavt Merve'de biter. Orada kıbleye dönüp tekbir, tehlil ve dua et; ardından tıraş olup ihramdan çık.")}
    for n in range(1, 8)
]

SAY_NOT = (
    "Sa'y 7 şavttır: Safa → Merve 1, Merve → Safa 2 diye sayılır; Safa'dan başlar, Merve'de biter. "
    "Diyanet Hac İlmihali'ne göre Safa ve Merve'de kıbleye dönülüp tekbir ve tehlil getirilir, eller kaldırılarak dua edilir. "
    "Her şavt için ayrı bir dua yazılmamıştır; şavtlarda dilediğiniz dua ve zikri okuyabilirsiniz."
)

# Farz namazlardan sonra yapılan tesbihat. Her adım: ad, Arapça, okunuş (None ise okunuş motoru üretir), anlam, adet, not.
TESBIHAT = [
    {"ad": "Istiğfar", "ar": "أَسْتَغْفِرُ اللَّهَ", "ok": "Estağfirullâh.", "an": "Allah'tan bağışlanma dilerim.", "adet": 3, "not": "Selam verdikten sonra üç defa."},
    {"ad": "Selam duası", "ar": "اللَّهُمَّ أَنْتَ السَّلَامُ وَمِنْكَ السَّلَامُ تَبَارَكْتَ يَا ذَا الْجَلَالِ وَالْإِكْرَامِ",
     "ok": "Allâhümme entes-selâm ve minkes-selâm, tebârakte yâ zel-celâli vel-ikrâm.",
     "an": "Allah'ım! Sen selamsın (her türlü eksiklikten uzaksın), selam sendendir. Ey celal ve ikram sahibi, şanın ne yücedir!", "adet": 1, "not": ""},
    {"ad": "Âyetü'l-Kürsî (Bakara, 255)",
     "ar": "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ ۚ لَا تَأْخُذُهُ سِنَةٌ وَلَا نَوْمٌ ۚ لَهُ مَا فِي السَّمَاوَاتِ وَمَا فِي الْأَرْضِ ۗ مَنْ ذَا الَّذِي يَشْفَعُ عِنْدَهُ إِلَّا بِإِذْنِهِ ۚ يَعْلَمُ مَا بَيْنَ أَيْدِيهِمْ وَمَا خَلْفَهُمْ ۖ وَلَا يُحِيطُونَ بِشَيْءٍ مِنْ عِلْمِهِ إِلَّا بِمَا شَاءَ ۚ وَسِعَ كُرْسِيُّهُ السَّمَاوَاتِ وَالْأَرْضَ ۖ وَلَا يَئُودُهُ حِفْظُهُمَا ۚ وَهُوَ الْعَلِيُّ الْعَظِيمُ",
     "ok": "Allâhü lâ ilâhe illâ hüve'l-hayyü'l-kayyûm, lâ te'huzühû sinetün ve lâ nevm, lehû mâ fi's-semâvâti ve mâ fi'l-ard, men zellezî yeşfeu indehû illâ bi-iznih, ya'lemü mâ beyne eydîhim ve mâ halfehüm, ve lâ yuhîtûne bi-şey'in min ilmihî illâ bi-mâ şâe, vesia kürsiyyühü's-semâvâti ve'l-ard, ve lâ yeûduhû hıfzuhümâ, ve hüve'l-aliyyü'l-azîm.",
     "an": "Allah, kendisinden başka ilah olmayandır. O, diridir, her şeyi ayakta tutandır. O'nu ne uyuklama tutar ne de uyku. Göklerde ve yerde ne varsa O'nundur. İzni olmadan O'nun katında şefaat edecek kimdir? O, kullarının önlerindekini ve arkalarındakini bilir. Onlar, O'nun dilediği kadarının dışında ilminden hiçbir şeyi kavrayamazlar. O'nun kürsüsü gökleri ve yeri kaplamıştır; onları korumak O'na ağır gelmez. O, yücedir, büyüktür.",
     "adet": 1, "not": ""},
    {"ad": "Sübhânallâh", "ar": "سُبْحَانَ اللَّهِ", "ok": "Sübhânallâh.", "an": "Allah, her türlü eksiklikten uzaktır.", "adet": 33, "not": "Otuz üç defa."},
    {"ad": "Elhamdülillâh", "ar": "الْحَمْدُ لِلَّهِ", "ok": "Elhamdülillâh.", "an": "Hamd (övgü ve şükür) Allah'adır.", "adet": 33, "not": "Otuz üç defa."},
    {"ad": "Allâhü ekber", "ar": "اللَّهُ أَكْبَرُ", "ok": "Allâhü ekber.", "an": "Allah en büyüktür.", "adet": 33, "not": "Otuz üç defa."},
    {"ad": "Tevhid (yüzü tamamlamak için)", "ar": "لَا إِلَٰهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَىٰ كُلِّ شَيْءٍ قَدِيرٌ",
     "ok": "Lâ ilâhe illallâhü vahdehû lâ şerîke leh, lehü'l-mülkü ve lehü'l-hamdü ve hüve alâ külli şey'in kadîr.",
     "an": "Allah'tan başka ilah yoktur; tektir, ortağı yoktur. Mülk O'nundur, hamd O'nadır, O her şeye kadirdir.", "adet": 1, "not": "Üç tesbihle 99 olur; bu söz yüzü tamamlar."},
    {"ad": "İhlâs, Felak ve Nâs", "ar": "", "ok": "", "an": "", "adet": 1,
     "not": "İhlâs, Felak ve Nâs sûrelerini birer kez oku (sabah ve akşam namazlarından sonra üçer kez okunması tavsiye edilir). Metinleri Kısa Sûreler bölümünde var."},
    {"ad": "Dua", "ar": "رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ",
     "ok": "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr.",
     "an": "Rabbimiz! Bize dünyada da iyilik ver, âhirette de iyilik ver ve bizi ateş azabından koru. (Bakara, 201)", "adet": 1,
     "not": "Eller açılarak dilediğin gibi dua edilir, sonunda “Âmin” denir ve eller yüze sürülür."},
]
TESBIHAT_NOT = (
    "Tesbihatın ayrıntıları yöreye ve mezhebe göre küçük farklar gösterebilir. Burada Türkiye'de yaygın olan sıra verildi. "
    "Yüzlük tesbihat 33 + 33 + 33 ve tevhidden oluşur. Sorularınız için Diyanet'e veya imamınıza danışabilirsiniz."
)

# Kıssalar ve hikâyeler. "sure": Kur'an'da anlatılanlar. "dini": hadis ve siyer kaynaklı olaylar.
# Metinler özet ve kendi ifademizdir; ayrıntı için ilgili sûre ve ayetlere bakınız.
KISSALAR = [
    {"id": "yusuf", "tur": "sure", "emoji": "🌟", "ad": "Hz. Yûsuf'un Hikâyesi", "kaynak": "Yûsuf sûresi, 4-101",
     "ozet": [
         "Yûsuf sûresi, Kur'an'ın “en güzel kıssa” diye nitelediği anlatıdır. Hz. Yûsuf çocukken rüyasında on bir yıldızın, güneşin ve ayın kendisine secde ettiğini görür. Babası Hz. Yâkub rüyayı kardeşlerine anlatmamasını söyler; çünkü onların kıskanıp bir tuzak kuracağını bilir. Yâkub, bu rüyanın Yûsuf'a büyük bir geleceğin işareti olduğunu sezmiştir.",
         "Kardeşleri, babalarının Yûsuf'u ve kardeşi Bünyâmin'i daha çok sevdiğini düşünerek kıskanır. Babalarını ikna edip Yûsuf'u gezmeye götürürler ve onu kuyuya atarlar. Akşam ağlayarak gelip “Onu kurt yedi” derler, kanlı bir gömlek de gösterirler. Yâkub gerçeği sezer ve “Artık bana güzel bir sabır gerekir” der. Yoldan geçen bir kervan kuyudan Yûsuf'u çıkarır ve onu Mısır'da birkaç para karşılığında satar.",
         "Yûsuf, Mısır'da Aziz'in evinde büyür. Aziz'in eşi onu kötülüğe çağırır; Yûsuf “Allah'a sığınırım” diyerek reddeder ve iffetini korur. Kadın iftira atar; sonunda ortaya çıkan deliller Yûsuf'un temiz olduğunu gösterir. Buna rağmen Yûsuf yıllarca zindanda kalır. Zindanda iyi ahlâkıyla tanınır, mahkûm arkadaşlarının rüyalarını yorumlar ve onları tevhide çağırır.",
         "Yıllar sonra Mısır kralı bir rüya görür: Yedi zayıf inek yedi semiz ineği yemektedir. Zindandan çıkan eski arkadaş Yûsuf'u hatırlar, Yûsuf rüyayı şöyle yorumlar: Yedi yıl bolluk, ardından yedi yıl kıtlık gelecektir; bolluk yıllarında ürün başağında saklanmalıdır. Kral onun güvenilirliğine ve ilmine hayran kalır. Yûsuf iftiradan temize çıkarıldıktan sonra ülkenin hazinelerinin başına geçer.",
         "Kıtlık yıllarında Kenan diyarından kardeşleri yiyecek almaya Mısır'a gelir. Yûsuf onları tanır, onlar onu tanımaz. Daha sonra küçük kardeşi Bünyâmin'i de getirirler ve Yûsuf onu yanında alıkoyar. Yâkub, iki oğlunun acısıyla gözlerinin nuru gidecek kadar üzülür, ama umudunu kesmez: “Allah'ın rahmetinden ancak kâfirler ümit keser.”",
         "Sonunda Yûsuf kendini tanıtır. Kardeşleri mahcup olup hatalarını itiraf eder. Yûsuf onlara “Bugün size hiçbir kınama yok. Allah sizi bağışlasın” der. Gömleğini babasına gönderir; gömlek yüzüne konunca Yâkub'un gözleri açılır. Bütün aile Mısır'a gelir. Anne babası ve kardeşleri Yûsuf'un önünde saygıyla eğilir ve çocukluk rüyası gerçek olur. Yûsuf “Rabbim, bana mülk verdin ve rüya yorumunu öğrettin” diye şükreder ve salih olarak vefat etmek için dua eder.",
     ],
     "dersler": ["Güzel sabır: şikâyet etmeden Allah'a güvenmek.", "Kötülüğe karşı af ve iyilik; Yûsuf kardeşlerini kınamadı.", "İffeti ve dürüstlüğü korumak, zorluk da olsa yoldan sapmamak.", "Kıskançlık aileyi bile parçalayabilir; hased kalbi zehirler.", "Her zorluğun sonunda Allah'ın takdirinde bir hayır ve hikmet vardır."]},
    {"id": "adem", "tur": "sure", "emoji": "🌍", "ad": "Hz. Âdem'in Yaratılışı", "kaynak": "Bakara, 30-39; A'râf, 11-25",
     "ozet": [
         "Kur'an'a göre Allah meleklere “Ben yeryüzünde bir halife yaratacağım” buyurdu. Melekler, orada fesat çıkaracak ve kan dökecek birinin yaratılmasının hikmetini sordular. Allah “Ben sizin bilmediğinizi bilirim” diye cevap verdi. Bu, insanın yeryüzünde sorumluluk taşıyan özel bir varlık olarak yaratıldığını gösterir.",
         "Allah Âdem'i çamurdan yarattı, ona ruhundan üfledi ve ona “isimlerin” tamamını öğretti. Sonra bu isimleri meleklere sordu; melekler “Sen'i tenzih ederiz, bizim senin öğrettiğinden başka bilgimiz yok” dediler. Âdem ise onları haber verdi. Böylece ilmin insana verilen büyük bir üstünlük olduğu görüldü.",
         "Allah meleklere Âdem'e secde etmelerini emretti; hepsi secde etti, yalnız İblis etmedi. İblis “Ben ondan daha hayırlıyım; beni ateşten, onu çamurdan yarattın” diyerek kibirlendi ve Allah'ın rahmetinden kovuldu. O da kıyamete kadar insanları saptırmak için mühlet istedi.",
         "Allah Âdem'e ve eşine “Cennette yaşayın, dilediğiniz yerden yiyin; ama şu ağaca yaklaşmayın” buyurdu. Şeytan onlara fısıldadı ve “Rabbiniz sizi bu ağaçtan, melek olmayın ya da ebedî kalmayın diye menetti” diyerek aldattı; yemin de etti. Âdem ile eşi yasak ağaçtan tattılar ve çıplaklıkları kendilerine göründü; yapraklarla örtünmeye başladılar.",
         "Rabbi onlara seslendi: “Ben size bu ağacı yasaklamadım mı; şeytanın size açık bir düşman olduğunu söylemedim mi?” Âdem ile eşi hemen pişman oldular ve “Rabbimiz, kendimize zulmettik; bizi bağışlamaz ve merhamet etmezsen mutlaka ziyana uğrayanlardan oluruz” diye yalvardılar. Âdem Rabbinden birtakım kelimeler aldı ve Allah tevbesini kabul etti.",
         "Allah onları yeryüzüne indirdi; orada belirli bir süre yaşayacak ve faydalanacaklardı. Kendilerine, gelecek hidayete uyanların korku ve üzüntü yaşamayacağı bildirildi. Böylece yeryüzü hayatı bir ceza olarak değil, hidayet ve imtihanla birlikte yeni bir başlangıç olarak anlatılır. İlk hata, inatla değil pişmanlık ve tevbeyle sonuçlanmıştır.",
     ],
     "dersler": ["Kibir, insanı hak yoldan alıkoyar; İblis'in düşüşü kibirdendir.", "Hata yapmak insanidir, tevbe kapısı daima açıktır.", "Şeytan insanın açık düşmanıdır ve hep süslü sözlerle yaklaşır.", "İlim, insana verilen en büyük üstünlüklerden biridir.", "Pişman olup hemen Allah'a dönmek, hatayı bir yükselişe çevirir."]},
    {"id": "nuh", "tur": "sure", "emoji": "🚢", "ad": "Hz. Nûh ve Tufan", "kaynak": "Hûd, 25-48; Nûh sûresi",
     "ozet": [
         "Hz. Nûh, Kur'an'da ilk büyük peygamberlerden biri olarak anılır. Kavmi putlara tapıyordu; Nûh onları gece gündüz, açık ve gizli yollarla tek Allah'a çağırdı. Kur'an'a göre aralarında “elli yıl eksik bin yıl” kaldı. Ona çağrısını anlatırken “Ben size apaçık bir uyarıcıyım; Allah'tan başkasına kulluk etmeyin” der.",
         "Kavminin ileri gelenleri “Sen bizim gibi bir insandan başka bir şey değilsin; sana da en aşağıdan görünenler uyuyor” dediler ve onu yalanladılar. Nûh, yoksulları kovmayacağını, çünkü hesabın Allah'a ait olduğunu söyledi. Kavmi inat edip “Doğru söylüyorsan bizi tehdit ettiğin azabı getir” dedi. Çok az kişi iman etti.",
         "Sonunda Allah Nûh'a “Kavminden artık iman edecek yoktur” diye bildirdi ve gözetimi altında bir gemi yapmasını emretti. Nûh gemiyi yaparken yanından geçen kavminin ileri gelenleri onunla alay etti. Nûh onlara “Bugün siz bizimle alay ediyorsanız, biz de sizinle alay edeceğiz” dedi.",
         "Emir geldi ve yerden sular kaynadı, gökten sağanak indi. Allah Nûh'a her canlıdan birer çift, ailesinden helak hükmü verilmiş olanlar dışındakileri ve iman edenleri gemiye almasını bildirdi. Nûh “Bismillâh, geminin yürümesi de durması da Allah'ın adıyladır” diyerek gemiye bindi. Gemi, dağlar gibi dalgalar arasında akıp gitti.",
         "Nûh'un oğlu gemiye binmeyi reddetti ve “Beni sudan koruyacak bir dağa sığınacağım” dedi. Nûh “Bugün Allah'ın emrinden koruyacak hiçbir şey yoktur; yalnız O'nun merhamet ettiği kurtulur” dedi. Arada bir dalga girdi ve oğul boğulanlardan oldu. Nûh duasında oğlunu da kastetince Allah ona, onun ailesinden sayılmadığını, çünkü yaptığı işin salih olmadığını bildirdi ve cahillerden olmamasını öğütledi.",
         "Sular çekildi, iş bitti ve gemi Cûdî üzerine oturdu. Nûh ve beraberindekilere “Bizim tarafımızdan selamla ve bereketlerle in” denildi. Böylece iman edenler kurtuldu, inkâr edenler boğuldu. Kur'an bu olayı sonradan gelenler için bir ibret olarak anlatır ve Nûh'un sabrını Peygamberimiz'e de örnek gösterir.",
     ],
     "dersler": ["Hak yolda sabır ve devamlılık; sonuç görünmese de görev bırakılmaz.", "Akrabalık, imanın yerini tutmaz; kurtuluş iman ve salih amelledir.", "Allah'ın emrine uyanlar için kurtuluş vardır.", "Alay ve inat, helakın sebeplerindendir.", "İnsanların azlığı veya çokluğu hakkın ölçüsü değildir."]},
    {"id": "ibrahim", "tur": "sure", "emoji": "🔥", "ad": "Hz. İbrâhîm'in İmtihanları", "kaynak": "Enbiyâ, 51-70; Sâffât, 83-113; Bakara, 124-129",
     "ozet": [
         "Hz. İbrâhîm, Kur'an'da “Allah'ın dostu” (Halîl) ve tevhidin önderi olarak anılır. Babası ve kavmi putlara tapıyordu. İbrâhîm onlara “Bu heykeller de neyin nesi, onlara tapıp duruyorsunuz?” diye sordu. Gökyüzündeki yıldıza, aya ve güneşe bakıp onların batıp gittiğini, battığı için Rab olamayacağını gösterdi ve “Ben yüzümü gökleri ve yeri yaratana çevirdim” dedi.",
         "Kavmi dışarı çıkıp ortalık boşalınca İbrâhîm putların yanına gitti, “Yemez misiniz, konuşmaz mısınız?” dedi ve onları kırdı; yalnız en büyüğünü bıraktı. Döndüklerinde “Bunu kim yaptı?” diye sordular. İbrâhîm “Belki şu büyükleri yapmıştır; sorun bakalım konuşabiliyorlarsa” dedi. Ancak bir an düşünüp kendilerini kınadılar; fakat sonra inat ederek “Sen bunların konuşmadığını bilirsin” dediler.",
         "Kavmi “Onu yakın ve tanrılarınıza yardım edin” dedi ve büyük bir ateş yaktı. Allah ateşe “Ey ateş! İbrâhîm'e karşı serin ve selamet ol!” buyurdu (Enbiyâ, 69). İbrâhîm zarar görmedi; kavmi ona bir tuzak kurmak istemişti, Allah onları en çok ziyana uğrayanlar kıldı. Sonra o vatanını bırakıp Allah'a hicret etti ve “Ben Rabbime gidiyorum, O bana yol gösterecek” dedi.",
         "Yaşlılığında Allah ona salih bir oğul olan İsmâîl'i verdi. Oğul biraz büyüyüp onunla çalışacak çağa gelince İbrâhîm rüyasında onu kurban ettiğini gördü. Oğluna fikrini sordu; oğul “Babacığım, sana emredileni yap; inşallah beni sabredenlerden bulacaksın” dedi. İkisi de teslim oldu ve İbrâhîm oğlunu yüzüstü yatırdı. Tam o anda Allah “Ey İbrâhîm! Rüyayı gerçekleştirdin” diye seslendi ve oğula karşılık büyük bir kurbanlık verdi. Âlimlerin çoğuna göre bu oğul İsmâîl'dir; Kur'an'da adı açıkça geçmez.",
         "İbrâhîm ve İsmâîl daha sonra Kâbe'nin temellerini yükselttiler ve “Rabbimiz, bizden kabul buyur; sen işitensin, bilensin” diye dua ettiler. Kendi soyundan Müslüman bir ümmet ve içlerinden bir peygamber çıkması için de yalvardılar. Bu dua, sonradan Peygamberimiz'in gelişiyle anlam bulan bir dua olarak anlaşılır.",
         "Kur'an İbrâhîm'i “başlı başına bir ümmet”, Allah'a boyun eğen, tek Allah'a yönelen ve müşriklerden olmayan biri olarak över. Hac ibadetinin birçok bölümü ve kurban bayramı onun hatırasını yaşatır. Kur'an, Peygamberimiz'e de “İbrâhîm'in dinine uy” diye bildirmiştir (Nahl, 123).",
     ],
     "dersler": ["Allah'a tam teslimiyet; en sevilen şeyi bile emre feda edebilmek.", "Hakkı söylemekten çekinmemek, kalabalığa değil doğruya uymak.", "Güvenin, imtihanı rahmete çevirmesi; Allah teslim olanı korur.", "Akıl yürütüp araştırarak gerçeğe ulaşmak övülmüştür.", "Dua ile amel birlikte yürür; İbrâhîm duayı yaparken Kâbe'yi de inşa etti."]},
    {"id": "musa", "tur": "sure", "emoji": "🌊", "ad": "Hz. Mûsâ ve Firavun", "kaynak": "Kasas, 3-43; Tâhâ, 9-98; Şuarâ, 10-68",
     "ozet": [
         "Firavun, Mısır'da büyüklenmiş, halkını gruplara ayırmış ve İsrâiloğulları'nın erkek çocuklarını öldürtüyordu. Doğum sırasında Mûsâ'nın annesine Allah “Onu emzir; ondan endişe edersen nehre bırak, korkma, üzülme; onu sana geri döndüreceğiz ve peygamberlerden kılacağız” diye vahyetti. Anne bebeği sandığa koyup nehre bıraktı ve kızına izlemesini söyledi.",
         "Sandığı Firavun'un ailesi buldu. Firavun'un eşi “O benim ve senin için göz aydınlığıdır, onu öldürmeyin” dedi. Mûsâ, kendisine getirilen süt annelerin hiçbirini emmedi. Bu sırada kız kardeşi “Size onu bakacak bir aile göstereyim mi?” diye sordu; böylece Mûsâ annesine geri döndü, sarayda yetişti. Kur'an bunu “gözü aydın olsun diye” anlatır.",
         "Yetişkin Mûsâ bir gün şehirde kavga eden iki adamdan birine yardım ederken yumruğuyla istemeden onun ölümüne sebep oldu. Hemen pişman olup Allah'tan bağışlanma diledi. Haberi duyunca korkarak Medyen'e kaçtı; orada iki kızın hayvanlarını suladı ve onların babasının yanında yıllarca çalıştı, ondan evlendi.",
         "Ailesiyle dönerken Tûr tarafında bir ateş gördü. Yaklaşınca Allah ona seslendi: “Ben senin Rabbinim; ayakkabılarını çıkar, sen mukaddes vadidesin.” Ona peygamberlik verildi; asası yılana, eli de parlak bir nura dönüşecekti. Kardeşi Hârûn'u yardımcı olarak istedi ve Allah dileğini kabul etti. İkisi Firavun'a gidip ona yumuşak söz söylemekle görevlendirildi.",
         "Firavun İsrâiloğulları'nı serbest bırakmayı reddetti ve mucizelere sihir dedi. Bir bayram gününde sihirbazlarla karşılaştırdı. Sihirbazlar iplerini ve sopalarını attı; Mûsâ asasını atınca asa onların uydurduklarını yuttu. Sihirbazlar hemen secdeye kapanıp “Hârûn ve Mûsâ'nın Rabbine iman ettik” dediler. Firavun onları tehdit etse de vazgeçmediler.",
         "Allah Mûsâ'ya kullarını gece götürmesini vahyetti. Firavun ve ordusu arkalarından yetişince İsrâiloğulları “Yakalandık” dedi; Mûsâ “Hayır, Rabbim benimle beraberdir, bana yol gösterecek” dedi. Asasını denize vurunca deniz yarıldı ve her parça büyük bir dağ gibi oldu. Mûsâ ve kavmi geçti; takip eden Firavun ve ordusu suya gömüldü. Boğulurken “İsrâiloğulları'nın iman ettiği Allah'a iman ettim” dedi; fakat bu iman, geç kalmış olduğu için kabul görmedi.",
     ],
     "dersler": ["Zalimin gücü ne kadar büyük olursa olsun Allah'ın takdiri üstündür.", "Allah'a tevekkül; annenin sandığı nehre bırakması buna örnektir.", "Hakkı kabul eden, hataya düşmüş olsa bile tevbe ile kurtuluşa erebilir.", "Hakka çağrı yumuşak sözle yapılmalıdır.", "Hakikat karşısında sihir ve gösteriş çöker."]},
    {"id": "yunus", "tur": "sure", "emoji": "🐋", "ad": "Hz. Yûnus ve Balık", "kaynak": "Sâffât, 139-148; Enbiyâ, 87-88",
     "ozet": [
         "Hz. Yûnus, Ninova halkına gönderilen peygamberdir (Kur'an'da şehir adı geçmez; tefsirlerde Ninova olarak bildirilir). Uzun süre kavmini tek Allah'a çağırdı, fakat onlar iman etmedi. Yûnus sabırsızlanıp “azap geliyor” diyerek, Allah'tan açık bir izin almadan kavminin yanından ayrıldı. Kur'an bunu “öfkeli bir halde gittiği” diye anlatır.",
         "Yûnus bir gemiye bindi. Tefsirlerde anlatıldığına göre yolda gemi sıkıntıya düştü ve içindekilerden birini denize atmaya karar verildi; Kur'an'a göre kura çekildi ve kura Yûnus'a çıktı. O da denize atıldı. Hemen büyük bir balık onu yuttu; fakat Kur'an Yûnus'un kınanacak hâlde olduğunu belirtir.",
         "Balığın karnında üç karanlığın içinde, Yûnus şöyle dua etti: “Senden başka ilah yoktur. Seni tenzih ederim. Ben gerçekten zalimlerden oldum.” (Enbiyâ, 87). Kur'an, eğer o Allah'ı çok anan biri olmasaydı kıyamete kadar balığın karnında kalacağını bildirir. Allah duasını kabul etti ve onu üzüntüden kurtardı; “İşte biz müminleri böyle kurtarırız” buyurdu.",
         "Balık onu çıplak bir kıyıya bıraktı. Yûnus hasta ve zayıf hâldeydi. Allah onun üzerine “yakṭîn” cinsinden bir bitki bitirdi (Sâffât, 146); tefsirlerde bunun kabak gibi geniş yapraklı bir bitki olduğu söylenir ve gölgesinin ona iyi geldiği anlatılır.",
         "Sâffât sûresine göre Yûnus yüz bin veya daha fazla kişiye gönderilmişti; onlar iman etti ve Allah onları belirli bir süre nimetlendirdi. Yûnus sûresinde ise (98. ayet), azap yaklaşırken iman edip bundan fayda gören tek topluluğun Yûnus'un kavmi olduğu, Allah'ın onlardan dünya hayatındaki zillet azabını kaldırdığı bildirilir.",
         "Peygamberimiz (s.a.v.) “Beni Yûnus b. Mettâ'dan üstün tutmayın” buyurarak peygamberlerin birbirine karşı büyüklenme konusunda dikkatli olmasını öğütlemiştir. Yûnus'un balığın karnındaki duası, yüzyıllardır sıkıntıya düşen müminlerin dilinde bir sığınaktır.",
     ],
     "dersler": ["Sıkıntıdayken en güzel çıkış yolu tevbe ve duadır.", "Sabırsızlık yerine Allah'ın hükmünü beklemek gerekir.", "Pişmanlık ve dönüş her zaman kabul görür; kavmi de samimi tevbeyle azaptan kurtuldu.", "Allah'ı çok anmak, zor günde kişiyi kurtarır.", "Peygamberler bile imtihana tabidir; hata sonrası dönüş şereftir."]},
    {"id": "eyyub", "tur": "sure", "emoji": "🌿", "ad": "Hz. Eyyûb ve Sabır", "kaynak": "Enbiyâ, 83-84; Sâd, 41-44",
     "ozet": [
         "Hz. Eyyûb, Kur'an'da sabrın en güzel örneği olarak anılan peygamberdir. Tefsirlerde ve rivayetlerde, onun önceleri zengin, sağlıklı ve çok çocuk sahibi bir kimse olduğu, sonra çok ağır bir hastalıkla ve kayıplarla imtihan edildiği anlatılır. Kayıpların ayrıntıları Kur'an'da yoktur; ayrıntılı hikâyeler sonraki rivayetlere dayanır.",
         "Kur'an, Eyyûb'un durumunu kısaca şöyle özetler: “Eyyûb'u da an. Hani Rabbine ‘Bana zarar dokundu; sen merhametlilerin en merhametlisisin’ diye seslenmişti.” (Enbiyâ, 83). Ayrıca Sâd sûresinde “Şeytan bana bir yorgunluk ve azap dokundurdu” (Sâd, 41) dediği nakledilir. Onun dili şikâyet değil, yalnız Allah'a arz-ı hâldi.",
         "Rivayetlere göre bu süre uzun yıllar sürdü; en yakınları bile zamanla uzaklaştı. Eşi onun yanında kaldı ve ona hizmet etti. Eyyûb, bu zorluk içinde Allah'a şükretmeyi ve O'nu anmayı bırakmadı. Kur'an onu “çok sabırlı” ve “çok yönelen” bir kul olarak över.",
         "Allah onun duasını kabul etti ve ona “Ayağını yere vur; işte yıkanıp içecek serin bir su” buyurdu (Sâd, 42). Bu suyla yıkanıp içince şifa buldu. Allah ona ailesini ve onlarla birlikte bir mislini daha verdi; bu, kendinden bir rahmet ve ibadet edenlere bir hatırlatma olarak anlatılır.",
         "Sâd sûresinde, Eyyûb'un bir yemin ettiği ve Allah'ın ona “eline bir deste al, onunla vur ve yeminini bozma” diye hafif bir çıkış yolu gösterdiği bildirilir (Sâd, 44). Tefsirlerde bu yeminin, hastalığı sırasında eşine bir kusuru yüzünden belirli sayıda vurma yemini olduğu anlatılır; ayrıntı rivayetlere dayanır. Ayet de Allah'ın ona kolaylık sağladığını gösterir.",
         "Kur'an hikâyeyi “Biz onu sabırlı bulduk; ne güzel kuldu! Çünkü o çok yönelendi.” sözleriyle bitirir. Bu yüzden Eyyûb adı, güçlük karşısında sabır ve güzel tevekkülün sembolü olmuştur.",
     ],
     "dersler": ["Sabır, şikâyetsizlik değil Allah'a yönelmektir; derdini yalnız O'na açmak.", "Şifa ve rahmet Allah'tan gelir.", "Her zorluğun ardından kolaylık vardır.", "Zor günde yakınların sadakati değerlidir; eşi onu yalnız bırakmadı.", "Nimet de imtihandır, sıkıntı da; ikisinde de Allah'ı anmak gerekir."]},
    {"id": "suleyman", "tur": "sure", "emoji": "🐜", "ad": "Hz. Süleymân, Karınca ve Belkıs", "kaynak": "Neml, 15-44",
     "ozet": [
         "Hz. Süleymân, Hz. Dâvûd'un oğludur. Allah, Dâvûd'a ve Süleymân'a ilim verdi; onlar da “Bizi inanmış kullarının çoğundan üstün kılan Allah'a hamdolsun” dediler. Süleymân babasına vâris oldu ve ona “Ey insanlar! Bize kuşların dili öğretildi ve her şeyden verildi; bu apaçık bir lütuftur” diyerek şükretti. Ona rüzgâr, cinler ve kuşlar da hizmet ettirildi.",
         "Bir gün Süleymân'ın ordusu insan, cin ve kuşlardan oluşan sıralar hâlinde karınca vadisine geldi. Bir karınca “Ey karıncalar! Yuvalarınıza girin, Süleymân ve ordusu farkında olmadan sizi ezmesin” dedi. Süleymân onun sözüne gülümsedi ve “Rabbim, bana ve anne babama verdiğin nimete şükretmemi, razı olacağın salih amel işlememi ilham et” diye dua etti.",
         "Süleymân kuşları yoklarken Hüdhüd'ü göremedi ve “Eğer apaçık bir mazeret getirmezse onu cezalandırırım” dedi. Hüdhüd çok geçmeden gelip “Senin bilmediğin bir şeyi öğrendim; Sebe'den sana kesin bir haber getirdim” dedi. Orada bir kadının hükmettiğini, her şeyin kendisine verildiğini, ama kendisinin ve halkının Allah'ı bırakıp Güneş'e secde ettiğini bildirdi. (Kur'an'da kadının adı geçmez; rivayetlerde Belkıs denir.)",
         "Süleymân, Hüdhüd'ün doğruluğunu sınayacağını söyleyip ona bir mektup verdi; mektup “Bismillâhirrahmânirrahîm. Bana karşı büyüklük taslamayın ve Müslüman olarak bana gelin” içerikliydi. Kraliçe ileri gelenlerine danıştı; onlar güçlü ve savaşçı olduklarını söyledi, kraliçe ise “Krallar bir ülkeye girince onu bozar” diyerek hediye göndermeyi tercih etti. Süleymân hediyeyi geri çevirdi ve “Allah'ın bana verdiği sizin verdiğinizden daha hayırlıdır” dedi.",
         "Kraliçe Süleymân'a gelmeye hazırlanırken, Süleymân çevresindekilere onun tahtını kendisinden önce getirecek birini sordu. Yanındaki Kitap'tan bilgisi olan biri, “Gözünü açıp kapayıncaya kadar ben onu sana getiririm” dedi ve tahtı gerçekten orada gördü. Süleymân “Bu Rabbimin lütfudur; şükredecek miyim, nankörlük mü edeceğim diye beni denemek için” dedi.",
         "Kraliçe geldiğinde ona “Senin tahtın böyle mi?” diye soruldu; o da “Sanki odur” dedi. Süleymân'ın sarayına girmesi söylenince zemini bir su havuzu sanıp paçalarını çekti; Süleymân ona zeminin camla döşenmiş sağlam bir saray olduğunu bildirdi. Bunun üzerine kraliçe “Rabbim, ben kendime zulmettim; Süleymân'la birlikte âlemlerin Rabbi Allah'a teslim oldum” dedi.",
     ],
     "dersler": ["Güç ve imkân, şükür ile anlamlıdır; Süleymân nimet karşısında hamd etti.", "En küçük canlıya bile değer vermek; Süleymân karıncayı dinledi.", "Akıl ve istişare ile hakkı kabul etmek; kraliçe önce danıştı, sonra teslim oldu.", "Hükümdar bile hesap sorar, haber teyit eder.", "Mülk ve ilim Allah'ın bir imtihanıdır."]},
    {"id": "kehf", "tur": "sure", "emoji": "⛰️", "ad": "Ashâb-ı Kehf (Mağara Arkadaşları)", "kaynak": "Kehf, 9-26",
     "ozet": [
         "Rivayete göre Mekkeli müşrikler, Yahudi âlimlerin önerisiyle Peygamberimiz'e üç soru sordu; mağaradaki gençler bunlardan biriydi ve Kehf sûresi bu olayı anlatır. Kur'an “Mağara ve Rakîm sahiplerini şaşırtıcı mı sandın?” diyerek, bunun Allah'ın ayetleri arasında sıradan bir olay olduğunu hatırlatır.",
         "Anlatıya göre bunlar bir grup genç idi ve Rableri'ne iman etmişlerdi; Allah onların hidayetini artırdı. Kavimleri ise Allah'ı bırakıp başka ilahlara tapıyordu. Gençler “Rabbimiz göklerin ve yerin Rabbidir; O'ndan başka ilaha tapmayız” dediler. Sonra “Onlardan ve Allah'tan başka taptıklarından uzaklaşınca mağaraya sığının; Rabbiniz size rahmetinden yayar” diyerek bir mağaraya çekildiler.",
         "Allah onları mağarada kulaklarına perde indirerek uzun yıllar uyuttu. Güneş doğarken mağaranın sağından, batarken solundan onları geçip giderdi; onlar mağaranın geniş bir yerindeydi. Onları uyanıkmış gibi görürdünüz; Allah onları sağa sola çevirirdi, köpekleri de eşikte ön ayaklarını uzatmıştı. Kur'an, bu yaşananların Allah'ın ayetlerinden olduğunu söyler.",
         "Allah onları uyandırdı; birbirlerine “Ne kadar kaldınız?” diye sordular, “Bir gün veya günün bir kısmı kadar” dediler. Sonra “Rabbiniz ne kadar kaldığınızı daha iyi bilir” deyip içlerinden birini gümüş para ile şehre yiyecek almaya gönderdiler; dikkatli davranmasını ve kimseye sezdirmemesini söylediler. Çünkü yakalanırlarsa taşlanacaklarından veya dinlerine döndürülmekten korkuyorlardı.",
         "Allah, onların uyuyup kaldığını insanlara duyurdu ki Allah'ın vaadinin gerçek olduğunu ve kıyametin şüphesiz geleceğini bilsinler. Kur'an, sonradan halkın bu konuda tartışmaya başladığını, kimisinin mağaranın üstüne bir yapı yapalım, kimisinin ise bir mescit yapalım dediğini bildirir. Gençlerin sayısı konusunda da tartışmalar olduğunu, bunu en iyi Allah'ın bildiğini söyler. Mağarada kalma süresini “üç yüz yıl ve dokuz yıl daha” diye bildirir ve “Allah daha iyi bilir” der.",
         "Peygamberimiz'e, bu konuda tartışmaya girmeyip sadece açık bilgi kadarını konuşması öğütlenir; ayrıca “Yarın şunu yapacağım” denmemesi, “inşallah” ile birlikte söylenmesi hatırlatılır. Böylece kıssa, iman uğruna fedakârlığın ve tevhidin korunmasının bir örneği hâline gelir.",
     ],
     "dersler": ["İmanı korumak için gerekirse çevreden ayrılmak ve Allah'a sığınmak.", "Allah'a sığınan kimseye rahmet ulaşır.", "Diriliş hakikattir; uyku ve uyanış ölüm ve dirilişi hatırlatır.", "Gelecek için konuşurken “inşallah” demek.", "Sayı ve ayrıntıya takılmak yerine ibreti görmek."]},
    {"id": "hizir", "tur": "sure", "emoji": "🧭", "ad": "Hz. Mûsâ ve Hızır", "kaynak": "Kehf, 60-82",
     "ozet": [
         "Hz. Mûsâ bir gün İsrâiloğulları'na hitap ederken kendisine “En bilgin kimdir?” diye soruldu ve o “Benim” dedi. Hadis-i şerifte anlatıldığına göre Allah ona, iki denizin birleştiği yerde kendisinden daha bilgili bir kulunun bulunduğunu bildirdi (Buhârî). Mûsâ o kulu bulmak için, yanındaki genç hizmetçisiyle yola çıktı ve “Yıllarca yürüsem de varacağım” dedi. Kur'an kul'un adını vermez; hadiste onun Hızır olduğu belirtilir.",
         "Yanlarına azık olarak bir balık almışlardı; iki denizin birleştiği yerde balığı unuttular ve balık denize yolunu tuttu. Biraz ilerleyince Mûsâ yemek istedi; genç balığı unuttuğunu hatırladı. Mûsâ “İşte aradığımız buydu” diyerek geri döndü ve Allah'ın kendisine rahmet ve ilim verdiği bir kulu buldu.",
         "Mûsâ ona “Sana öğretilen bilgiden bana da öğretmen için seni izleyebilir miyim?” dedi. Kul “Sen benimle sabredemezsin; içyüzünü kavrayamadığın bir şeye nasıl sabredersin?” dedi. Mûsâ “İnşallah beni sabırlı bulacaksın, hiçbir işte sana karşı gelmeyeceğim” dedi. Kul da “Bir şeyi sormayacaksın; ben sana kendim açıklayana kadar” şartını koydu.",
         "İlk olarak bir gemiye bindiler; kul geminin tahtalarından birini deldi. Mûsâ “Halkı boğmak için mi deldin?” diye itiraz etti. Sonra bir çocukla karşılaştılar, kul onu öldürdü; Mûsâ “Bir cana karşılık olmadan temiz bir canı mı öldürdün?” dedi. Üçüncü olarak bir köye gelip yiyecek istediler, köylüler ağırlamadı; kul orada yıkılmak üzere bir duvarı onardı. Mûsâ “İsteseydin bunun için bir ücret alırdın” dedi.",
         "Üçüncü itirazdan sonra kul “İşte bu seninle benim aramızın ayrılışıdır; sabredemediğin şeylerin yorumunu sana bildireceğim” dedi. Gemi, denizde çalışan yoksul kimselerindi; peşlerinde her sağlam gemiyi zorla alan bir kral vardı, bu yüzden onu kusurlu yaptı. Çocuğun anne babası mümindi; çocuğun onları azgınlığa ve inkâra sürüklemesinden korkuldu, Allah onlara daha temiz ve daha merhametli bir çocuk verecekti.",
         "Duvar ise şehirdeki iki yetim oğlana aitti ve altında onların bir hazinesi vardı; babaları salih bir kimseydi. Rabbin, onların erginliğe erip hazinelerini çıkarmasını diledi. Kul son olarak “Bunların hiçbirini kendi isteğimle yapmadım” dedi. Kur'an, Hızır'ın bunları Allah'ın emriyle ve rahmetiyle yaptığını bildirir. Hadise göre Peygamberimiz “Keşke Mûsâ sabretseydi de bize daha çok haber verilseydi” buyurmuştur (Buhârî).",
     ],
     "dersler": ["Gördüğümüz olayların ardında bilmediğimiz hikmetler olabilir.", "İlim yolunda sabır ve tevazu; en bilgin bile öğrenmeye devam eder.", "Her şeyin gerçek yüzünü yalnız Allah bilir.", "“Ben en iyisini bilirim” demekten kaçınılmalı, ilmi Allah'a havale etmeli.", "Zahiren zarar görünen şeyin ardında rahmet gizli olabilir."]},
    {"id": "zulkarneyn", "tur": "sure", "emoji": "🧱", "ad": "Zülkarneyn", "kaynak": "Kehf, 83-98",
     "ozet": [
         "Kehf sûresine göre insanlar Peygamberimiz'e Zülkarneyn'i sordular. Allah “Ondan size bir hatıra anlatacağım” diye bildirir. Zülkarneyn'e yeryüzünde imkân ve güç verilmiş, her şeyin yolunu bulacak sebepler bahşedilmişti. Kur'an onun kim olduğunu, hangi çağda veya nerede yaşadığını açıkça söylemez; kimliği konusunda tefsirlerde farklı görüşler vardır.",
         "Zülkarneyn önce bir yol tuttu ve güneşin battığı yere ulaştı; güneşi bulanık bir su kaynağında batıyor gibi gördü ve orada bir kavim buldu. Allah ona “Ya cezalandırırsın ya da onlara güzel davranırsın” diye seçenek verdi. Zülkarneyn “Zulmedeni cezalandıracağız, sonra Rabbine döndürülür ve O onu görülmemiş bir azapla azaplandırır; iman edip salih amel işleyene ise güzel bir karşılık vardır, ona kolay işler söyleyeceğiz” dedi.",
         "Sonra başka bir yol tuttu ve güneşin doğduğu yere ulaştı; orada güneşin kendilerine bir perde koymadığı bir kavim buldu. Bunun ardından yine bir yol izledi ve iki dağın arasına gelince, neredeyse hiçbir sözü anlamayan bir topluluk buldu.",
         "Bu topluluk “Ey Zülkarneyn! Yecûc ve Mecûc yeryüzünde bozgunculuk yapıyor; senin bizimle onların arasına bir set yapman karşılığında sana bir vergi verelim mi?” dediler. Zülkarneyn “Rabbimin bana verdiği imkân daha hayırlıdır; siz bana güçle yardım edin, ben aranıza bir sed kurayım” dedi.",
         "“Bana demir kütleleri getirin” dedi; iki dağın arası dolunca “Körükleyin” dedi; demir ateş kesilince “Bana erimiş bakır getirin ki üstüne dökeyim” dedi. Böylece Yecûc ve Mecûc ne ona tırmanabildi ne de onu delebildi.",
         "Zülkarneyn işi bitirince “Bu Rabbimin bir rahmetidir; Rabbimin vaadi geldiği zaman O, onu yerle bir eder; Rabbimin vaadi haktır” dedi. Kur'an burada bir başarıyı kendisine değil Allah'a nispet eden, gücünü adalet ve yardım için kullanan bir yöneticinin örneğini verir. Yecûc-Mecûc'ün kıyamet alametlerinden olduğu da bildirilmiştir.",
     ],
     "dersler": ["Güç, adaletle birlikte olunca hayır getirir.", "Yardım karşılığında dünya malı beklememek; “Rabbimin verdiği daha hayırlıdır.”", "Her başarı Allah'ın rahmetidir; gurur yerine şükür.", "İyi yönetici zalime karşı sert, iyiye karşı yumuşaktır.", "Sorunu halkın katkısıyla birlikte çözmek en sağlam yoldur."]},
    {"id": "meryem", "tur": "sure", "emoji": "🌴", "ad": "Hz. Meryem ve Hz. Îsâ", "kaynak": "Âl-i İmrân, 35-59; Meryem, 16-35",
     "ozet": [
         "İmrân'ın eşi, doğacak çocuğunu yalnız Allah'a hizmet için adamıştı. Kız doğunca “Rabbim, onu kız doğurdum; erkek kız gibi değildir. Adını Meryem koydum; onu ve soyunu kovulmuş şeytandan sana sığındırırım” dedi (Âl-i İmrân, 35-36). Allah Meryem'i güzel bir kabulle karşıladı ve onu güzel bir bitki gibi yetiştirdi. Zekeriyyâ'yı da onun bakımına verdi.",
         "Zekeriyyâ her mihrapta Meryem'in yanına girdiğinde onun yanında bir rızık bulurdu. “Ey Meryem, bu sana nereden?” diye sorardı; Meryem “O, Allah katındandır; Allah dilediğine hesapsız rızık verir” derdi. Bu olay, Zekeriyyâ'nın yaşlılığında Allah'tan bir çocuk istemesine de vesile oldu. Melekler Meryem'e “Allah seni seçti, arındırdı ve âlemlerin kadınları üzerine seçkin kıldı; Rabbine kunut et, secde et ve rükû edenlerle rükû et” dedi.",
         "Meryem bir gün ailesinden ayrılıp doğu tarafında bir yere çekildi ve araya perde gerdi. Allah ona Cebrâil'i tam bir insan şeklinde gönderdi. Meryem “Eğer Allah'tan korkuyorsan, senden Rahmân'a sığınırım” dedi. Cebrâil “Ben yalnız Rabbinin elçisiyim; sana temiz bir oğlan vermek için geldim” dedi. Meryem “Bana bir beşer dokunmadığı ve ben iffetsiz de olmadığım hâlde bana nasıl çocuk olur?” dedi. Cebrâil “Böyledir; Rabbin ‘Bu bana kolaydır’ dedi” diye cevap verdi.",
         "Doğum sancısı onu bir hurma ağacının dibine götürdü; “Keşke bundan önce ölseydim ve unutulup gitseydim” dedi. Altından bir ses ona “Üzülme; Rabbin ayağının altında bir su akıttı. Hurma ağacının gövdesini silkele, sana taze hurma düşürsün. Ye, iç, gözün aydın olsun” dedi. Kendisine, insanlardan biri çıkarsa “Ben Rahmân için oruç adadım, bugün hiçbir insanla konuşmayacağım” demesi bildirildi.",
         "Çocuğunu kucaklayıp kavmine geldiğinde “Ey Meryem, çok kötü bir şey yaptın! Ey Hârûn'un kız kardeşi, baban kötü biri değildi, annen de iffetsiz değildi” dediler. Meryem yalnız çocuğa işaret etti. “Beşikteki bebekle nasıl konuşuruz?” dediler. Bebek konuştu: “Ben Allah'ın kuluyum. O bana kitap verdi ve beni peygamber yaptı. Nerede olursam olayım beni bereketli kıldı; yaşadığım sürece namaz ve zekâtı bana emretti; beni anneme iyi davranan biri yaptı, zorba ve bedbaht yapmadı.” (Meryem, 30-32).",
         "Allah, Îsâ'nın doğuşunu Âdem'in yaratılışına benzetir: Onu topraktan yarattı, sonra “Ol” dedi ve oldu (Âl-i İmrân, 59). Kur'an, Îsâ'yı Allah'ın kulu ve elçisi olarak tanıtır; ona İncil verildiğini, mucizelerle desteklendiğini bildirir. Meryem de Kur'an'da adı geçen tek kadındır ve onun adıyla bir sûre vardır.",
     ],
     "dersler": ["Allah'a tevekkül eden yalnız kalmaz; Meryem'e rızık ve yardım gönderildi.", "İffet, teslimiyet ve sabır.", "Allah'ın kudreti sebeplere bağlı değildir.", "İftira karşısında sabırla Allah'a güvenmek, sonunda haklıyı ortaya çıkarır.", "Anne, çocuğa yön veren en önemli kişilerdendir; İmrân'ın eşinin adağı ve duası buna örnek."]},
    {"id": "fil", "tur": "sure", "emoji": "🐘", "ad": "Fil Olayı", "kaynak": "Fîl sûresi",
     "ozet": [
         "Fîl sûresi şöyle başlar: “Rabbinin fil sahiplerine ne yaptığını görmedin mi? Onların tuzaklarını boşa çıkarmadı mı?” (Fîl, 1-2). Siyer kaynaklarına göre bu olay, Peygamberimiz'in doğduğu yıl, Mekke'de yaşandı ve Araplar için o yıl “Fil Yılı” oldu. Bu yüzden sûre, Mekkelilerin çok iyi bildiği bir olayı hatırlatır.",
         "Rivayetlere göre Yemen'i Habeşistan adına yöneten Ebrehe, San'a'da büyük bir kilise yaptırmış ve Arapların hac için Mekke'ye değil buraya gelmesini istemişti. Bunda başarılı olamayınca Kâbe'yi yıkmaya karar verdi ve içinde filler bulunan büyük bir orduyla Mekke'ye doğru yürüdü. Araplar yolda onu durdurmaya çalıştılar ama başaramadılar.",
         "Ebrehe'nin askerleri Mekke yakınında Abdülmuttalib'in develerini de aldı. Abdülmuttalib Ebrehe'ye gidip develerini istedi. Ebrehe “Sana şaşırdım; ben senin atalarının dini olan Kâbe'yi yıkmaya geldim, sen develerini soruyorsun” deyince, Abdülmuttalib “Ben develerin sahibiyim; Kâbe'nin de bir sahibi var, onu o korur” dedi. Bu söz siyer kitaplarında geçen meşhur bir rivayettir.",
         "Mekkeliler, bu orduyla başa çıkamayacaklarını anlayıp dağlara çekildiler. Abdülmuttalib ve bazı kişiler Kâbe'nin yanında Allah'a dua etti. Sabah olunca Ebrehe orduya Mekke'ye girmesini emretti; ancak rivayete göre başlarındaki fil çöküp ilerlemedi, yönünü başka tarafa çevirince yürüyordu.",
         "Bunun üzerine Allah “Üzerlerine sürü sürü kuşlar gönderdi; bu kuşlar onlara pişmiş çamurdan taşlar atıyordu; böylece onları yenmiş ekin yaprağı gibi yaptı.” (Fîl, 3-5). Kur'an kuşların cinsini belirtmez; “ebâbil” sürü sürü anlamına gelir. Tefsirlerde taşların küçük ama etkili olduğu ve orduyu perişan ettiği anlatılır; Ebrehe de dönüş yolunda ağır bir hastalıktan hayatını kaybetmiştir (rivayet).",
         "Mekke, bu olaydan sonra Araplar arasında daha da saygın hâle geldi; Kâbe'nin ve Kureyş'in itibarı arttı. Kureyş sûresi de bu güvenlik ve nimetleri hatırlatarak onları “bu evin Rabbine kulluk etmeye” çağırır. Allah'ın Kâbe'yi koruması, kısa süre sonra bu evin yanında doğacak son peygamberin müjdesi gibi görülmüştür.",
     ],
     "dersler": ["Zulüm ve kibir sonunda yenilir.", "Kâbe'nin koruyucusu Allah'tır.", "Güç, haksızlık için kullanıldığında boşa gider.", "Çaresiz görünen yerde Allah'ın yardımı, hiç beklenmeyen yoldan gelir.", "Nimeti hatırlayıp O'na şükretmek gerekir."]},
    {"id": "kabil", "tur": "sure", "emoji": "🐦", "ad": "Kâbil ile Hâbil", "kaynak": "Mâide, 27-31",
     "ozet": [
         "Kur'an, Âdem'in iki oğlunun haberini “gerçek olarak” anlatır (Mâide, 27). Kur'an isimlerini vermez; kaynaklarda Kâbil ve Hâbil olarak bilinirler. İkisi de Allah'a yaklaşmak için bir kurban sundu. Birinin kurbanı kabul edildi, öbürününki kabul edilmedi. Kurbanı kabul edilmeyen, kardeşine “Seni mutlaka öldüreceğim” dedi.",
         "Kardeşi ona şöyle cevap verdi: “Allah ancak takvâ sahiplerinden kabul eder. Sen beni öldürmek için elini uzatsan da ben seni öldürmek için elimi uzatmam; çünkü ben âlemlerin Rabbi Allah'tan korkarım.” (Mâide, 27-28). Ona, hem günahı hem de kendi günahını yüklenerek ateş ehlinden olmasından endişe ettiğini de söyledi. Burada, haksızlığa karşı bile haksızlıkla karşılık vermeyen bir takva örneği vardır.",
         "Fakat öteki kardeşinin nefsi onu kardeşini öldürmeye sürükledi ve onu öldürdü; böylece ziyana uğrayanlardan oldu (Mâide, 30). Kıskançlık ve öfke, onun hayır ve doğru tavrını örttü. Kur'an burada ilk cinayeti ve nefsin insanı nasıl felakete sürükleyebileceğini gösterir.",
         "Sonra Allah, ona kardeşinin cesedini nasıl örtüp gömeceğini göstermek için yeri eşeleyen bir karga gönderdi. Katil bunu görünce “Yazıklar olsun bana! Şu karga kadar olup da kardeşimin cesedini örtmekten âciz mi kaldım?” dedi ve pişman olanlardan oldu (Mâide, 31). Bazı rivayetlerde cesedin bir süre taşındığı anlatılır; Kur'an ayrıntıya girmez.",
         "Bu olaydan dolayı Allah, İsrâiloğulları'na şu hükmü yazdı: “Kim bir cana kıymamış veya yeryüzünde bozgunculuk yapmamış birini öldürürse, bütün insanları öldürmüş gibidir; kim de bir canı kurtarırsa bütün insanları kurtarmış gibidir.” (Mâide, 32). Bu ayet, insan hayatının kutsallığını vurgular.",
         "Hadis-i şerifte Peygamberimiz, haksız yere işlenen her cinayetten Âdem'in ilk oğlunun da pay aldığını, çünkü ilk öldürme usulünü o başlattığını buyurmuştur (Buhârî, Müslim). Bu kıssa, kıskançlığın, bir adım atıldığında nasıl bir yıkıma dönüşebileceğini ve pişmanlığın ilk adımının hatayı görmek olduğunu gösterir.",
     ],
     "dersler": ["Kıskançlık insanı felakete sürükler.", "Haksız yere bir can almak, bütün insanlığı öldürmek gibidir (Mâide, 32).", "Pişmanlığın ilk adımı, hatayı görmektir.", "Allah ancak takvâ sahiplerinden kabul eder; niyet ve ihlâs esastır.", "Kötülüğe kötülükle karşılık vermemek, güçlü bir ahlâktır."]},
    {"id": "lokman", "tur": "sure", "emoji": "💡", "ad": "Lokmân'ın Oğluna Öğütleri", "kaynak": "Lokmân, 12-19",
     "ozet": [
         "Kur'an, Lokmân'a hikmet verildiğini bildirir ve “Allah'a şükret; kim şükrederse kendisi için şükretmiş olur” der (Lokmân, 12). Lokmân'ın peygamber olup olmadığı konusunda farklı görüşler vardır; Kur'an onu yalnız hikmet sahibi bir kul olarak anar. Onun adıyla anılan sûrede oğluna yaptığı öğütler, öğüt verirken nasıl bir üslup izleneceğinin örneğidir.",
         "İlk öğüt tevhiddir: “Yavrucuğum, Allah'a ortak koşma; çünkü şirk gerçekten büyük bir zulümdür.” (Lokmân, 13). Hemen ardından anne babaya iyilik anlatılır; anne çocuğunu zahmet üstüne zahmetle taşımış ve iki yıl emzirmiştir. Anne baba şirk koşmaya zorlarsa onlara itaat edilmez, ama dünyada onlarla güzellikle geçinilir.",
         "Sonra hesap bilinci öğretilir: “Yavrucuğum, yapılan iş bir hardal tanesi ağırlığında olsa, bir kayanın içinde veya göklerde veya yerde bulunsa bile Allah onu getirir.” (Lokmân, 16). Böylece küçük sayılan iyilik ve kötülüklerin bile Allah katında kaybolmayacağı hatırlatılır.",
         "Üçüncü bölüm ibadet ve toplumsal sorumluluktur: “Yavrucuğum, namazı dosdoğru kıl, iyiliği emret, kötülükten alıkoy ve başına gelene sabret; çünkü bunlar azmedilecek işlerdendir.” Namaz Allah ile bağı, iyiliği emretmek toplumla bağı, sabır ise imtihanlara dayanmayı güçlendirir.",
         "Sonra ahlâk öğüdü gelir: “İnsanlardan yüzünü çevirme; yeryüzünde böbürlenerek yürüme; çünkü Allah, kendini beğenmiş ve övünen kimseyi sevmez. Yürüyüşünde ölçülü ol, sesini alçalt; çünkü seslerin en çirkini eşeklerin sesidir.” (Lokmân, 18-19). Böylece tevazu, nezaket ve ölçü ahlâkı hem davranışta hem konuşmada öğretilir.",
         "Bu öğütlerin hepsi “yavrucuğum” diye başlayan sevgi dolu bir hitapla yapılır. Gerçek öğüt sert bir azar değil, şefkatli bir uyarıdır. Lokmân kıssası, bir babanın evladına hayatın temel ilkelerini nasıl aktaracağını gösterir ve sûre bu yüzden aile terbiyesinin kaynaklarından sayılır.",
     ],
     "dersler": ["Hikmet, öğütte nezaket ve sevgidir.", "Tevhid ve ahlak birlikte öğretilir.", "Tevazu en güzel davranıştır; kibir ve gösteriş sevilmez.", "Küçük gördüğümüz iyilik ve kötülüğün bile hesabı vardır.", "Anne babaya iyilik, imandan sonraki ilk görevlerdendir."]},
    {"id": "karun", "tur": "sure", "emoji": "💰", "ad": "Kârûn'un Kibri", "kaynak": "Kasas, 76-82",
     "ozet": [
         "Kur'an'a göre Kârûn, Mûsâ'nın kavminden idi ve onlara karşı azgınlık etti (Kasas, 76). Ona o kadar hazine verilmişti ki anahtarları bile güçlü bir topluluğa ağır gelirdi. Kavmi ona “Şımarma; Allah şımaranları sevmez. Allah'ın sana verdiği ile âhiret yurdunu ara; dünyadan da nasibini unutma. Allah sana iyilik ettiği gibi sen de iyilik et; yeryüzünde bozgunculuk arama” dedi.",
         "Kârûn şöyle karşılık verdi: “Bu bana, bende olan bir bilgi sayesinde verildi.” Kur'an, Allah'ın ondan önce kendisinden daha güçlü ve daha çok mal toplamış nesilleri helak ettiğini hatırlatır ve günahkârların günahları hakkında sorgusuz yüzleştirileceğini bildirir. Böylece servetini bir imtihan değil, kendi başarısı sayması onun kibrini artırdı.",
         "Bir gün büyük bir gösterişle kavminin karşısına çıktı. Dünya hayatını isteyenler “Keşke bize de Kârûn'a verilen gibi verilseydi; gerçekten o büyük bir pay sahibidir” dediler. Kendilerine ilim verilenler ise “Yazıklar olsun size! İman edip salih amel işleyenler için Allah'ın sevabı daha hayırlıdır; ona ancak sabredenler kavuşur” dediler.",
         "Sonra Allah onu da evini de yere geçirdi. Allah'tan başka ona yardım edecek bir topluluk yoktu ve kendini kurtaracak durumda değildi. Dün onun yerinde olmayı arzulayanlar “Vay! Allah kullarından dilediğine rızkı genişletir ve daraltır. Allah bize lütufta bulunmasaydı bizi de yere geçirirdi. Vay! Kâfirler kurtuluşa ermez.” dediler.",
         "Kasas sûresi bu hikâyenin ardından “İşte âhiret yurdunu, yeryüzünde büyüklük ve bozgunculuk istemeyenlere veririz; sonuç takvâ sahiplerinindir” der (Kasas, 83). Buradaki mesaj, malın kendisinin kötü olmadığı, ama onu nankörlük ve kibirle kullanmanın felaket getirdiğidir.",
         "Tefsir ve tarih kaynaklarında Kârûn'un zenginliği ve onunla ilgili birçok detay anlatılır; bunların çoğu rivayettir. Kur'an ise asıl noktaya odaklanır: Servet, ilim veya güç kişiyi Allah'tan uzaklaştırıyorsa, o nimet bir bela olur. Bu yüzden Kârûn, kibirli zenginliğin simgesi hâline gelmiştir.",
     ],
     "dersler": ["Servet bir imtihandır, başarı değil.", "Kibir, nimetin sonudur.", "Gerçek kazanç âhirettedir; dünyadan da nasibimizi unutmamalıyız.", "Zenginlikte iyilik yapmak, malı Allah'a şükürle kullanmaktır.", "Başkasının nimetine imrenmek yerine sabretmek ve Allah'ın sevabını aramak."]},
    {"id": "hira", "tur": "dini", "emoji": "🌙", "ad": "Hira'da İlk Vahiy", "kaynak": "Alak sûresi, 1-5; Buhârî, Bed'ü'l-vahy 3",
     "ozet": [
         "Peygamberimiz (s.a.v.) peygamberlikten önce de Mekke'nin ahlâksızlıklarından uzak durur ve yalnız kalmayı severdi. Hz. Âişe'nin anlattığına göre vahyin başlangıcı uykuda görülen doğru rüyalar oldu; gördüğü her rüya sabah aydınlığı gibi çıkıyordu. Sonra yalnızlık ona sevdirildi ve Hira Mağarası'nda günler boyunca ibadet edip tefekkür etmeye çekildi (Buhârî, Bed'ü'l-vahy 3).",
         "Kırk yaşlarında Ramazan ayında bir gün mağarada iken ona melek geldi ve “Oku!” dedi. Peygamberimiz “Ben okuma bilen biri değilim” dedi. Melek onu tutup sıktı, sonra bıraktı ve yine “Oku!” dedi; aynı cevabı alınca ikinci ve üçüncü kez sıktı. Sonra “Yaratan Rabbinin adıyla oku. O, insanı alaktan yarattı. Oku! Rabbin sonsuz kerem sahibidir; kalemle öğreten, insana bilmediğini öğretendir” ayetlerini okudu (Alak, 1-5).",
         "Peygamberimiz bu ayetlerle yüreği titreyerek evine, Hz. Hatice'nin yanına döndü ve “Beni örtün, beni örtün” dedi. Heyecanı yatışınca durumu ona anlattı ve “Kendimden korktum” dedi. Hz. Hatice ona şu sözleri söyledi: “Hayır, vallahi Allah seni asla utandırmaz; çünkü sen akrabalık bağlarını gözetirsin, sözün doğrudur, zayıfların yükünü taşırsın, yoksula verirsin, misafiri ağırlarsın ve hak yolunda çıkan musibetlerde yardım edersin.”",
         "Sonra Hz. Hatice onu, Hristiyan olup İncil'i bilen amcasının oğlu Varaka b. Nevfel'e götürdü. Varaka olanları dinleyince “Bu, Allah'ın Mûsâ'ya indirdiği Nâmûs'tur. Keşke o gün genç olsaydım; kavmin seni çıkaracağı zaman hayatta olsaydım” dedi. Peygamberimiz “Onlar beni çıkaracak mı?” diye sordu; Varaka “Evet, senin getirdiğin gibi bir şey getiren herkes düşmanlıkla karşılaşmıştır” dedi.",
         "Hadisin devamında, bir süre sonra Varaka'nın vefat ettiği ve vahyin bir süre kesildiği anlatılır. Peygamberimiz bu aralığı üzüntüyle geçirdi; daha sonra Cebrâil yine göründü ve Müddessir sûresinin ilk ayetleri indi: “Ey örtünüp bürünen! Kalk ve uyar.” Böylece risâlet görevi başladı.",
         "Hira'daki bu ilk karşılaşma, İslâm'ın ilim ve okumayla başladığını gösterir. İlk ayette “oku” emri, ilk surede “kalem” anılması, ilmin ve öğrenmenin değerini vurgular. Hz. Hatice'nin sözleri ise Peygamberimiz'in peygamberlikten önceki ahlâkına, ona gelen ilk desteğe ve güvene ışık tutar.",
     ],
     "dersler": ["Kur'an, “oku” emriyle başladı.", "Eşin ve yakınların desteği önemlidir; Hz. Hatice ilk destekçidir.", "İyilik yapanın Allah yanında değeri büyüktür, Allah onu utandırmaz.", "İlim ve kalem, vahyin ilk ayetlerinde yer alır.", "Tefekkür ve yalnız kalıp düşünmek, kalbi hazırlar."]},
    {"id": "hicret", "tur": "dini", "emoji": "🏜️", "ad": "Hicret ve Sevr Mağarası", "kaynak": "Tevbe, 40; Buhârî, Menâkıbü'l-Ensâr",
     "ozet": [
         "Mekke'de müşriklerin baskısı arttı; Peygamberimiz (s.a.v.) ashabına önce Habeşistan'a, sonra Medine'ye hicret etmelerini tavsiye etti. Medineli Ensâr, Akabe'de Peygamberimiz'e bağlılık sözü vermişti. Kureyşliler, Peygamberimiz'i etkisiz hâle getirmek için Dârünnedve'de toplandılar; siyer kaynaklarına göre her kabileden gençlerin birlikte ona saldırması ve kanının kabileler arasında dağılması kararlaştırıldı.",
         "Allah ona hicret izni verdi. Peygamberimiz, Hz. Ebû Bekir'e haber verip hazırlık yaptı; Hz. Ali'yi kendi yatağına bıraktı ve ona Mekkelilerin kendisine emanet ettiği malları sahiplerine vermesini söyledi. Gece, evini kuşatan müşriklerin arasından çıktı ve Hz. Ebû Bekir ile birlikte Mekke'nin güneyindeki Sevr Dağı'ndaki mağaraya sığındı.",
         "Müşrikler sabah yatakta Hz. Ali'yi görünce şaşırdılar; Peygamberimiz'i bulana yüksek bir ödül koydular ve izi sürmeye başladılar. Üç gün boyunca mağarada kaldılar; Hz. Ebû Bekir'in oğlu Abdullah geceleri onlara haber getirdi, çoban Âmir b. Füheyre ise koyunlarını sürerek izleri silip süt getirdi (siyer rivayeti).",
         "Müşrikler iz sürüp mağaranın ağzına kadar geldi. Hz. Ebû Bekir, Buhârî'deki rivayete göre “Ey Allah'ın Resûlü, onlardan biri ayaklarının altına baksa bizi görür” dedi. Peygamberimiz “Ey Ebû Bekir, Allah'ın üçüncü olduğu iki kişi hakkında ne düşünüyorsun?” diye cevap verdi. Kur'an bu anı “Üzülme, çünkü Allah bizimle beraberdir” diye anlatır (Tevbe, 40).",
         "Takipçiler döndükten sonra, kiraladıkları yol göstericiyle gizli yollardan Medine'ye doğru yola çıktılar. Yolda Sürâka b. Mâlik onları yakalamak için peşlerine düştü; atı iki kez yere battı ve Sürâka'dan sonunda vazgeçti. Peygamberimiz, Kubâ'ya ulaşınca orada bir mescit kurdu, sonra Medine'ye girdi.",
         "Medine halkı Peygamberimiz'i büyük bir sevinç ve coşkuyla karşıladı. Peygamberimiz, devesinin çöktüğü yerde bir ev ve mescit kurdu; Mescid-i Nebevî burada yükseldi. Muhâcir ile Ensâr arasında kardeşlik kuruldu. Hicret, İslâm tarihinde dönüm noktasıdır; sonradan Hz. Ömer döneminde hicri takvimin başlangıcı olarak kabul edilmiştir.",
     ],
     "dersler": ["Tedbir alınır, sonuç Allah'a bırakılır.", "Hakiki dostluk zor anda belli olur.", "Allah'a güven korkuyu yener.", "Davası uğruna vatanını bile bırakabilmek, imanın büyük bir sınavıdır.", "Emanete riayet; düşmanlara bile emanet iade edilmiştir."]},
    {"id": "magara", "tur": "dini", "emoji": "🪨", "ad": "Mağarada Mahsur Kalan Üç Kişi", "kaynak": "Buhârî, Müslim (hadis)",
     "ozet": [
         "Peygamberimiz (s.a.v.), kendinden önceki ümmetlerden üç kişinin başından geçeni şöyle anlattı (Buhârî, Müslim). Üç kişi yolculuk yapıyordu; yağmur yağınca bir mağaraya sığındılar. Dağdan bir kaya yuvarlandı ve mağaranın ağzını kapattı. Birbirlerine “Allah'a yalnız O'nun rızası için yaptığınız en güzel işleri hatırlayıp O'na dua edin; belki Allah sizi kurtarır” dediler.",
         "Birincisi şöyle dua etti: “Allah'ım, benim yaşlı anne babam vardı. Onlardan önce ne çoluk çocuğuma ne de kölelerime süt içirirdim. Bir gün odun için uzaklaştım, döndüğümde uyumuşlardı. Sütü sağıp kâseyi getirdim; onları uyandırmaya kıyamadım, çocuklarım ayaklarımın dibinde ağlarken bile uyanana kadar elimde kâseyle bekledim. Sabaha kadar böyle durdum. Bunu senin rızan için yaptığımı biliyorsan bizi açtır.” Kaya biraz aralandı ama çıkamadılar.",
         "İkincisi şöyle dedi: “Allah'ım, amcamın kızı vardı; onu herkesten çok severdim. Kendisine yaklaşmak istedim, fakat o razı olmadı, ancak kıtlık yılı geldiğinde yüz yirmi dinar karşılığında kendimi ona teslim etti. Kendisine güç yetirince ‘Allah'tan kork, hakkı olmayan mührü açma’ dedi. Ben de en çok sevdiğim biri olduğu hâlde ondan uzaklaştım ve ona verdiğim altını da ona bıraktım. Bunu senin rızan için yaptıysam bizi açtır.” Kaya biraz daha aralandı, yine çıkamadılar.",
         "Üçüncüsü şöyle dedi: “Allah'ım, işçiler tutmuştum ve hepsine ücretini verdim; yalnız biri ücretini almadan gitti. Ben onun ücretini işlettim, bereketlendi ve zamanla deve, sığır, koyun ve kölelere dönüştü. Bir gün adam gelip ‘Allah'tan kork, hakkımı ver’ dedi. ‘Şu gördüğün develer, sığırlar, koyunlar ve kölelerin hepsi senin’ dedim. Adam ‘Allah'tan kork, benimle alay etme’ dedi. ‘Seninle alay etmiyorum’ dedim. Hepsini alıp götürdü, bir şey bırakmadı. Bunu senin rızan için yaptıysam bizi açtır.”",
         "Bunun üzerine kaya tamamen açıldı ve üçü de yürüyerek mağaradan çıktılar. Hadis, kısa ama çok güçlü bir anlatımla, salih amelin zor günde kişiye nasıl vesile olduğunu gösterir.",
         "Üç kişinin ameli farklıdır: biri anne babaya iyilik, biri iffet, biri de emanet ve işçi hakkına riayettir. Hepsinde ortak olan, bunun Allah rızası için ve gösterişsiz yapılmış olmasıdır. Âlimler bu hadisi, dua ederken salih amelleri vesile kılmanın caiz olduğuna delil sayarlar.",
     ],
     "dersler": ["Gizlice yapılan salih amel, zor günde vesile olur.", "Anne babaya iyilik, iffet ve emanete riayet büyük değer taşır.", "Samimi dua kabul görür.", "Haram fırsat önüne çıksa bile Allah korkusuyla vazgeçmek büyük bir kazançtır.", "İşçinin hakkını vermek, hatta bereketlendirip teslim etmek güzel ahlâktır."]},
    {"id": "bilal", "tur": "dini", "emoji": "📣", "ad": "Hz. Bilâl-i Habeşî", "kaynak": "Siyer ve hadis kaynakları",
     "ozet": [
         "Bilâl-i Habeşî, Mekke'de Ümeyye b. Halef'in kölesi olarak yaşayan Habeşli bir kimseydi. Annesi Hamâme'dir. Peygamberimiz (s.a.v.) İslâm'ı duyurmaya başlayınca ilk Müslümanlar arasına katıldı. Müslüman olduğu anlaşılınca Mekke'nin zorbaları onu hedef aldı. Köle olduğu için onu koruyacak bir kabilesi yoktu.",
         "Siyer kaynaklarına göre Ümeyye onu öğle sıcağında Mekke'nin kızgın kumlarına yatırır, göğsüne ağır bir taş koyardı ve “Ya Muhammed'in Rabbini inkâr edeceksin ya da böyle kalacaksın” derdi. Bilâl ise acı içinde yalnız “Ahad, Ahad” (Allah birdir) diyerek imanından vazgeçmedi.",
         "Hz. Ebû Bekir bu duruma şahit olunca, Ümeyye'ye Bilâl'e karşılık bir bedel verip onu satın aldı ve azat etti. Bazı rivayetlerde bunun karşılığında Ümeyye'ye başka bir köle verildiği anlatılır. Böylece Bilâl hürriyetine kavuştu ve Peygamberimiz'in yakın sahabelerinden biri oldu.",
         "Hicretten sonra Medine'de ezan usulü kararlaştırılınca, Abdullah b. Zeyd'in gördüğü rüya üzerine ezanın şekli belirlendi. Peygamberimiz bu sözleri sesi güzel ve gür olduğu için Bilâl'e öğretmesini istedi ve o ilk müezzin oldu. Bilâl, yıllarca Medine'de Peygamberimiz'in müezzinliğini yaptı ve bu görevden dolayı “Peygamberimiz'in müezzini” olarak bilinir.",
         "Bir hadiste Peygamberimiz sabah namazından sonra ona “Ey Bilâl! İslâm'da yaptığın en umut verici amelini bana söyle; çünkü cennette ayak seslerini önümde duydum” buyurmuştur (Buhârî). Bilâl, abdest aldıkça mutlaka namaz kıldığını söylemiştir. Buhârî'de ayrıca Ebû Zer'in Bilâl'e “Ey siyah kadının oğlu” demesi üzerine Peygamberimiz'in “Sende hâlâ câhiliye vardır” diyerek bu tür bir üstünlük anlayışını reddettiği anlatılır.",
         "Siyer kaynaklarına göre Mekke'nin fethinde Bilâl, Kâbe'nin üstüne çıkıp ezan okudu. Bir zamanlar işkence gören köle, Mekke'nin en kutsal yerinde İslâm'ın çağrısını okudu. Peygamberimiz'in vefatından sonra Bilâl uzun süre ezan okuyamadı ve Şam tarafına gidip orada yaşadı; rivayetlere göre Şam'da vefat etti. Kur'an'da “Allah katında en değerliniz en takvâlı olanınızdır” (Hucurât, 13) buyrulur; Bilâl bu ilkenin canlı bir örneğidir.",
     ],
     "dersler": ["İman, işkenceye rağmen korunur.", "Üstünlük ancak takvâ iledir; renk ve soy üstünlük sebebi değildir.", "Özgürlük ve eşitlik İslâm'ın temel ilkelerindendir.", "Sabır ve sebat, Allah'ın yardımını getirir.", "Bir kimsenin sosyal konumu değil, gönlündeki iman değer belirler."]},
    {"id": "taif", "tur": "dini", "emoji": "⛰️", "ad": "Tâif Yolculuğu", "kaynak": "Buhârî, Bed'ü'l-halk 7; siyer",
     "ozet": [
         "Peygamberliğin onuncu yılında Peygamberimiz (s.a.v.) için Mekke çok zor bir yer hâline gelmişti. Kısa süre içinde sevgili eşi Hz. Hatice ile amcası Ebû Tâlib vefat etmiş, müşriklerin eziyeti daha da artmıştı. Ebû Tâlib'in himayesi de ortadan kalkınca Peygamberimiz, İslam'ı duyurabileceği ve destek bulabileceği yeni bir yer aradı.",
         "Mekke'ye yaklaşık yetmiş kilometre uzaklıktaki Tâif şehrine, azatlı kölesi Zeyd b. Hârise ile birlikte gitti. Siyer kaynaklarına göre orada on gün kadar kaldı ve şehrin ileri gelenleriyle tek tek görüştü. Onları Allah'a iman etmeye çağırdı, Mekkeliler'e karşı kendisine yardım etmelerini istedi.",
         "Ancak umduğu karşılığı bulamadı. İleri gelenler onu kaba sözlerle geri çevirdi, hatta alay ettiler. Ayrılırken de sokak çocuklarını ve ayak takımını peşine taktılar. Peygamberimiz taşlandı, mübarek ayakları kanadı. Zeyd ise onu korumaya çalışırken yaralandı.",
         "Peygamberimiz şehrin dışında, Utbe ve Şeybe adlı iki Mekkelinin bağına sığındı. Yorgun ve kırgın hâliyle Rabbine yöneldi: “Allah'ım! Gücümün zayıflığını, çaresizliğimi ve insanlar yanında değersizliğimi sana şikâyet ederim. Sen merhametlilerin en merhametlisisin. Yeter ki bana gazap etmemiş ol, bana gazabın yoksa umurumda değil.” Rivayete göre bağın sahipleri, Addâs adlı Hristiyan hizmetçileriyle ona bir tabak üzüm gönderdi. Peygamberimiz “Bismillah” diyerek yedi. Bu, Addâs'ın dikkatini çekti; konuşunca Peygamberimiz onun Yûnus (a.s.) ile aynı şehirden olduğunu öğrendi ve “O benim kardeşimdir, peygamberdi, ben de peygamberim” dedi.",
         "Hz. Âişe validemiz bir gün Peygamberimiz'e, Uhud gününden daha zor bir gün geçirip geçirmediğini sordu. Peygamberimiz Tâif'i anlattı ve Karnü's-Seâlib denilen yerde kendine geldiğini söyledi. Başını kaldırınca bir bulut gördü; içinde Cebrail vardı. Cebrail, Allah'ın kavmin sözlerini ve cevaplarını işittiğini, dağlar meleğini gönderdiğini bildirdi. Dağlar meleği selam verip “İstersen Ahşebeyn denilen iki dağı üzerlerine kapatırım” dedi.",
         "Peygamberimiz o acı günde bile intikam istemedi: “Hayır! Ben Allah'ın onların soyundan, yalnız Allah'a ibadet eden ve O'na hiçbir şeyi ortak koşmayan kimseler çıkarmasını umuyorum.” (Buhârî, Bed'ü'l-halk 7). Nitekim sonraki yıllarda Tâif halkının büyük bir kısmı Müslüman oldu.",
         "Tâif yolculuğu, davetin yalnız kolay zamanlarda değil en ağır sıkıntıda da sürdürüleceğini, merhametin öfkeden güçlü olduğunu gösteren unutulmaz bir örnektir.",
     ],
     "dersler": ["Kötülüğe karşı öfkeyle değil merhametle karşılık vermek.", "Derdi ve çaresizliği önce Allah'a arz etmek, O'na sığınmak.", "İntikam yerine karşıdakinin hidayetini ummak.", "Hak yolunda karşılaşılan zorluklar karşısında yılmamak."]},
    {"id": "kardeslik", "tur": "dini", "emoji": "🤝", "ad": "Muhacir ve Ensâr Kardeşliği", "kaynak": "Buhârî, Menâkıbü'l-Ensâr 3",
     "ozet": [
         "Mekke'de on üç yıl boyunca baskı gören Müslümanlar, Allah'ın izniyle Medine'ye hicret ettiler. Muhacirler denilen bu insanların çoğu evlerini, mallarını ve işlerini geride bırakmış, yeni şehre neredeyse hiçbir şey getirmeden gelmişti. Onları evlerinde ağırlayan Medineli Müslümanlara ise ensâr, yani yardımcılar denildi.",
         "Peygamberimiz (s.a.v.) Medine'ye gelince ilk işlerinden biri Mescid-i Nebevî'yi yaptırmak oldu. Kaynaklara göre ardından muhacirlerle ensâr arasında kardeşlik bağı kurdu; her muhacir bir Medineli ile kardeş ilan edildi. Bu, yalnız söz olarak kalmadı; ensâr kardeşliği gerçekten yaşadı. Kur'an bu tutumu şöyle över: Onlar, kendileri ihtiyaç içinde olsalar bile din kardeşlerini kendilerine tercih ederler (Haşr, 9).",
         "Buhârî'de bu kardeşliğin güzel bir örneği anlatılır. Muhacirlerden Abdurrahman b. Avf ile ensârdan Sa'd b. Rebî kardeş ilan edilmişti. Sa'd, Medine'nin en varlıklı kişilerinden biriydi. Abdurrahman'a şöyle dedi: “Ben ensârın en zenginlerindenim. Malımı ikiye böleyim, yarısını sana vereyim. İki eşim var, hangisini beğenirsen onu boşayayım, iddeti bitince onunla evlen.”",
         "Bu, olağanüstü bir cömertlikti. Abdurrahman b. Avf ise onurunu koruyarak şöyle karşılık verdi: “Allah malında ve ailende sana bereket versin. Bana çarşının yolunu göster.” Çarşıya gitti; ticaret yaptı, peynir ve tereyağı gibi şeyler alıp satarak kazanç sağladı. Çok geçmeden bir miktar para biriktirdi ve evlendi. Peygamberimiz onu üzerinde sarılık izi görünce sordu, o da evlendiğini söyledi; Peygamberimiz “Mehir olarak ne verdin?” diye sordu, “Bir hurma çekirdeği ağırlığında altın” cevabını aldı. Peygamberimiz, “Bir koyunla da olsa düğün yemeği ver” buyurdu.",
         "Bu olay iki taraflı güzelliği bir arada gösterir. Birincisi, ensârın malını ve evini paylaşırken gösterdiği içten cömertliktir. İkincisi, muhacirin yardımı kabul etmek yerine çalışarak kendi ayakları üzerinde durmayı seçmesidir. Peygamberimiz de el emeğiyle kazanmayı daima övmüştür.",
         "Böylece Medine'de toplumun temeli, kan bağına ve çıkara değil, iman kardeşliğine dayanan güçlü bir dayanışmayla atılmış oldu. Bu bağ, ilk Müslüman toplumun yeni şehirde ayakta kalmasında büyük rol oynadı.",
     ],
     "dersler": ["Paylaşmak ve ikram etmek imanın bir gereğidir.", "Yardım alırken de onuru korumak, çalışıp kazanmaya gayret etmek.", "Kardeşlik çıkara değil, inanca ve karşılıksız sevgiye dayanır.", "Başkasını kendine tercih etmek toplumu güçlendirir."]},
    {"id": "idris", "tur": "sure", "emoji": "📖", "ad": "Hz. İdrîs", "kaynak": "Meryem, 56-57; Enbiyâ, 85-86",
     "ozet": [
         "Hz. İdrîs, Kur'an-ı Kerîm'de adı iki yerde geçen peygamberlerdendir. Meryem sûresinde şöyle buyrulur: “Kitapta İdrîs'i de an. Şüphesiz o, çok doğru bir peygamberdi. Biz onu yüce bir makama yükselttik.” (Meryem, 56-57). Enbiyâ sûresinde ise İsmâil ve Zülkifl ile birlikte sabredenler arasında sayılır ve rahmete girdirildiği belirtilir (Enbiyâ, 85-86).",
         "Kur'an'da onun hayatı, kavmi veya yaşadığı olaylar hakkında ayrıntı verilmez. Yalnızca şu üç özelliği vurgulanır: doğruluk, sabır ve Allah katındaki yüksek derece. Bu kısa övgü bile onun ne kadar seçkin bir kul olduğunu göstermeye yeter.",
         "Tefsir ve kıssa kitaplarında İdrîs hakkında daha geniş bilgiler yer alır. Bunlara göre o, Hz. Âdem'den sonra gelen peygamberlerdendir; yazı yazan, kalemi kullanan, elbise diken ve ilimle uğraşan ilk kişilerden biri olarak anılır. Bazı kaynaklar onun gökbilimi ve hesapla ilgilendiğini de söyler. Ancak bunların hiçbiri Kur'an'da geçmez, kesin değildir ve rivayet olarak bilinmelidir. Bu bilgilerin önemli bir kısmı İsrâilî kaynaklara dayanır.",
         "“Yüce bir makama yükselttik” ifadesini müfessirler farklı yorumlamıştır. Bazıları bunu peygamberlik ve Allah katındaki derece olarak anlamış, bazıları ise onun bedenen göğe yükseltildiğini rivayet etmiştir. Mi'râc hadisinde Peygamberimiz'in İdrîs (a.s.) ile dördüncü gökte karşılaştığı rivayet edilmiştir (Buhârî, Salât 1; Müslim, Îmân 259). İdrîs, Peygamberimiz'i “Hoş geldin, salih kardeş ve salih peygamber” diyerek karşılamıştır.",
         "İsmini bildiğimiz, ama hayatının ayrıntısını bilmediğimiz bu peygamber, önemli bir noktayı hatırlatır: Allah katında değer, hikâyenin uzunluğuyla değil, kulun doğruluğu ve sabrıyla ölçülür.",
         "İlim ve ibadet birbirinden ayrı düşünülmemelidir. İdrîs'e atfedilen ilim ve yazı ile uğraşma rivayetleri, öğrenmenin ve yazmanın bu yolda ne kadar kıymetli olduğunu düşündürür; ancak asıl ölçü Kur'an'da bildirilen doğruluk ve sabırdır.",
     ],
     "dersler": ["Doğruluk ve sabır insanı Allah katında yüceltir.", "İlim ve ibadet birlikte yürür.", "Kur'an'da bildirilmeyen ayrıntıları kesin bilgi gibi aktarmamak gerekir."]},
    {"id": "hud", "tur": "sure", "emoji": "🌪️", "ad": "Hz. Hûd ve Âd Kavmi", "kaynak": "A'râf, 65-72; Hûd, 50-60; Fussilet, 15-16",
     "ozet": [
         "Nuh kavminden sonra yeryüzünde güçlü bir topluluk olarak Âd kavmi ortaya çıktı. Kur'an'a göre Allah onlara beden yönünden üstünlük vermişti. Onlar yüksek tepelere görkemli yapılar yapar, sanki sonsuza kadar yaşayacaklarmış gibi sağlam saraylar edinirlerdi (Şuarâ, 128-129). Yaşadıkları yer olarak Kur'an Ahkâf'ı, yani kumluk bölgeyi anar (Ahkâf, 21).",
         "Bütün bu nimetlere rağmen Allah'ı bırakıp putlara yöneldiler. Güçleri arttıkça kibirleri de arttı; “Bizden daha güçlü kim var?” diyorlardı (Fussilet, 15). Allah onlara kendi içlerinden birini, soyu ve ahlâkıyla tanınan Hûd'u peygamber olarak gönderdi.",
         "Hûd onlara şöyle seslendi: Allah'a kulluk edin, O'ndan başka tanrınız yoktur. Sizi Nuh kavminden sonra halifeler kıldığını, bedence üstün yaptığını hatırlayın. Ben sizden bunun karşılığında bir ücret istemiyorum; ücretim ancak âlemlerin Rabbine aittir. Rabbinizden bağışlanma dileyin, sonra O'na dönün ki üzerinize bol yağmur göndersin ve gücünüze güç katsın (Hûd, 50-52).",
         "Kavmin ileri gelenleri ise onu akılsızlıkla, yalancılıkla suçladı: “Biz seni bir akılsızlık içinde görüyoruz.” Atalarının yoluna bağlı kaldılar ve “Bize tehdit ettiğin azabı getir” diye meydan okudular. Hûd sakin cevap verdi: Ben âlemlerin Rabbinin elçisiyim, size öğüt veriyorum; ben size güvenilir bir öğüt vericiyim (A'râf, 67-68). Sonunda “Allah'a dayanıp güvendim” diyerek ayrıldı.",
         "Kur'an'a göre kavim yağmur beklerken ufukta bir bulut gördü ve sevindi. Oysa o, azap bulutuydu. Yedi gece sekiz gün süren şiddetli, soğuk ve uğultulu bir rüzgâr onları kırıp geçirdi; kavim kökü kurumuş hurma kütükleri gibi yere serildi (Hâkka, 6-7). Hûd ve ona inananlar ise Allah'ın rahmetiyle kurtuldu (Hûd, 58).",
         "Âd kavminin kıssası, gücüne ve zenginliğine güvenip hakikati yalanlayan toplumların akıbetini anlatır. Bedensel güç ve ihtişam, Allah'ın takdirine karşı bir sığınak olamaz.",
     ],
     "dersler": ["Güç ve servet, Allah'a karşı bir sığınak değildir.", "Kibir toplumları çöküşe götürür.", "Peygamberler karşılık beklemeden öğüt verir.", "Tövbe ve istiğfar nimetin artmasına vesiledir."]},
    {"id": "salih", "tur": "sure", "emoji": "🐪", "ad": "Hz. Sâlih ve Semûd Kavmi", "kaynak": "A'râf, 73-79; Hûd, 61-68; Şuarâ, 141-159",
     "ozet": [
         "Âd kavminden sonra gelen Semûd kavmi, Hicr bölgesinde yaşıyordu. Kur'an'a göre onlar ovalarda köşkler kuran, dağlardan görkemli evler oyan bir topluluktu; bahçeleri, pınarları, ekinleri ve hurmalıkları vardı (Şuarâ, 146-149). Allah'ın verdiği bu nimetlere rağmen yeryüzünde bozgunculuk yaptılar ve putlara yöneldiler.",
         "Allah onlara kendi içlerinden Sâlih'i peygamber olarak gönderdi. Sâlih, kavmini tevhide çağırdı: Allah'a kulluk edin, sizin O'ndan başka tanrınız yoktur. Bir kısmı, özellikle yoksullar ona inandı; büyüklenen ileri gelenler ise inananlarla alay edip “Sâlih'in Rabbinden gönderilmiş bir peygamber olduğunu biliyor musunuz?” diye sordular. İnananlar “Biz onunla gönderilene inanıyoruz” dedi; kibirlenenler ise “Biz sizin inandığınızı inkâr ediyoruz” cevabını verdi (A'râf, 75-76).",
         "Kavmi ondan bir mucize istedi. Allah da onlara kayadan bir dişi deve çıkardı. Sâlih şöyle dedi: İşte Allah'ın bu devesi size bir mucizedir; onu Allah'ın arazisinde otlamaya bırakın, ona kötülük yapmayın, yoksa elem dolu bir azap sizi yakalar (A'râf, 73). Kur'an'a göre su da paylaşılmıştı: bir gün kuyunun suyu devenin, bir gün halkındı (Şuarâ, 155; Kamer, 28).",
         "Bir süre sonra kavmin azgınları bu hükme dayanamadı. Kur'an, aralarından en bedbahtın harekete geçerek deveyi kestiğini bildirir (Şems, 12). Rivayetlerde bu kişinin adı Kudâr b. Sâlif olarak geçer; ancak bu ayrıntı Kur'an'da yoktur. Sâlih onlara üç gün mühlet verildiğini bildirdi: Evlerinizde üç gün daha yararlanın; bu, yalanlanmayacak bir tehdittir (Hûd, 65).",
         "Üç günün sonunda Allah'ın emri geldi. Şiddetli bir ses, bir sarsıntı onları yakaladı ve oldukları yerde diz üstü çöktüler; sanki orada hiç yaşamamış gibi oldular (Hûd, 67-68). Sâlih ve inananlar ise Allah'ın rahmetiyle kurtuldu. Sâlih, ayrılırken kavmine şöyle seslendi: Ben size Rabbimin elçiliğini duyurdum, size öğüt verdim; ama siz öğüt verenleri sevmiyorsunuz (A'râf, 79).",
         "Bu kıssa, Allah'ın emanetine ve koyduğu hükme saygısızlığın, nimete nankörlüğün sonunu gösterir. Peygamberimiz de Tebük seferi sırasında Hicr'den geçerken, bu yerin azaba uğramış kimselerin yurdu olduğunu hatırlatıp ağlayarak geçilmesini istemiştir (Buhârî, Enbiyâ 17).",
     ],
     "dersler": ["Allah'ın koyduğu hakka ve emanete saygı göstermek gerekir.", "Nimetlere nankörlük helâke götürür.", "Kibir, hakikati görmeye engeldir.", "Azabın geçmiş milletlerin yurtları bize ibret olmalıdır."]},
    {"id": "lut", "tur": "sure", "emoji": "🏙️", "ad": "Hz. Lût ve Kavmi", "kaynak": "A'râf, 80-84; Hûd, 77-83; Hicr, 58-77",
     "ozet": [
         "Hz. Lût, Hz. İbrâhim'in kardeşi oğludur ve onunla birlikte iman etmiştir. Allah onu, Sodom (Sedûm) denilen bölgede yaşayan bir kavme peygamber olarak gönderdi. Kur'an kavmin adını “Lût kavmi” diye anar. Bu toplum, kendilerinden önce âlemlerden hiç kimsenin yapmadığı büyük bir ahlâksızlığa saplanmıştı (A'râf, 80). Ayrıca yol kesiyor, toplantılarında da çirkin işler yapıyorlardı (Ankebût, 29).",
         "Lût onları şöyle uyardı: Sizden önce hiç kimsenin yapmadığı bu çirkin işi mi yapıyorsunuz? Siz haddi aşan bir topluluksunuz (A'râf, 80-81). Kavmin cevabı Kur'an'da kısa ve çarpıcıdır: “Onları, yani Lût'un ailesini şehrinizden çıkarın; çünkü onlar çok temiz kalmak isteyen insanlar!” (A'râf, 82). Böylece iyiliği ve temizliği suç saydılar.",
         "Allah'ın emriyle bir gün melekler insan suretinde önce İbrâhim'e uğradı, ona İshak'ı müjdeledi ve Lût kavmini helâk edeceklerini bildirdi. İbrâhim, yeğeninin durumunu sorunca melekler Lût ve ailesinin kurtarılacağını, yalnız eşinin geride kalanlardan olacağını söyledi (Ankebût, 31-32). Daha sonra melekler genç yolcular kılığında Lût'un yanına geldi.",
         "Lût onları görünce sıkıldı, çünkü kavminin ne yapacağını biliyordu. Gerçekten de şehir halkı koşarak evine geldi. Lût, “Allah'tan korkun, misafirlerim konusunda beni utandırmayın” diye yalvardı. Hatta “Benim şu kızlarım var, (meşru yola dönün)” diyerek onları doğru yola çağırdı (Hûd, 78). Ama kavmi hiçbirini dinlemedi. Melekler, Lût'a kendilerinin Rabbinin elçileri olduğunu söyleyip ona geceleyin ailesiyle birlikte yola çıkmasını, arkasına bakmamasını bildirdi (Hûd, 81).",
         "Sabah vakti şiddetli bir ses onları yakaladı; Allah şehri altüst etti ve üzerlerine pişirilmiş balçıktan taşlar yağdırdı (Hicr, 73-74). Lût'un eşi ise kavminin yanında durduğu, onlara destek olduğu için helâk edilenlerden oldu (Tahrîm, 10). Kur'an bu olayın aklını kullananlar için açık bir ibret olarak bırakıldığını bildirir (Ankebût, 35).",
         "Lût'un kıssası, toplumda ahlâkî çöküşün ve doğruyu söyleyeni dışlamanın sonunu gösterir. Aynı zamanda iman eden kişinin, çevresi ne kadar bozuk olursa olsun, hakkı söylemekten çekinmemesi gerektiğini hatırlatır.",
     ],
     "dersler": ["Ahlâkî bozulma toplumları çökertir.", "Hakkı söylemekten çekinmemek, dinlemeyene rağmen sabretmek.", "Doğruluğa ve temizliğe düşmanlık etmek helâk sebebidir.", "İnançsızlara destek olmak, yakınlık bile olsa kurtarmaz."]},
    {"id": "suayb", "tur": "sure", "emoji": "⚖️", "ad": "Hz. Şuayb ve Medyen Halkı", "kaynak": "A'râf, 85-93; Hûd, 84-95",
     "ozet": [
         "Medyen halkı, bugünkü Ürdün ve Arap Yarımadası'nın kuzeybatısı arasında kalan bölgede yaşayan bir topluluktu. Ticaretle uğraşıyorlar, ölçü ve tartıda hile yapıyorlar, insanların hakkını eksik veriyorlardı. Kur'an, bu hâlin yanında yol kesip insanları korkuttuklarını da bildirir (A'râf, 86). Allah onlara kendi içlerinden Şuayb'ı gönderdi.",
         "Şuayb kavmine şöyle dedi: Ey kavmim, Allah'a kulluk edin, sizin O'ndan başka tanrınız yoktur. Size Rabbinizden açık bir delil geldi. Ölçüyü ve tartıyı tam yapın, insanların eşyasını eksik vermeyin, yeryüzünde düzen kurulduktan sonra bozgunculuk yapmayın (A'râf, 85). Şuayb'ın güzel konuşması sebebiyle ona “peygamberlerin hatibi” denildiği rivayet edilir.",
         "Kavmin ileri gelenleri ise ona karşı çıktı. “Namazın mı sana, atalarımızın taptıklarını ya da mallarımız hakkında istediğimizi yapmayı terk etmemizi emrediyor?” diyerek alay ettiler (Hûd, 87). Onlar için dinle ticaret ayrı şeylerdi; Şuayb ise dürüstlüğün ibadetin bir parçası olduğunu öğretiyordu. Ona inananları tehdit ettiler: “Ey Şuayb, ya seni ve seninle birlikte inananları şehrimizden çıkaracağız ya da bizim dinimize döneceksiniz.”",
         "Şuayb, Allah'tan başka dayanağı olmadığını söyleyerek cevap verdi: Ben gücüm yettiği kadar düzeltmek istiyorum, başarım ancak Allah'tandır; ben O'na dayandım ve O'na yöneliyorum (Hûd, 88). Kavmine Nuh, Hûd, Sâlih ve Lût kavimlerinin uğradığı sonu hatırlattı; Lût kavminin ise onlardan uzak olmadığını söyledi (Hûd, 89). Ayrıca Rabbinden bağışlanma dilemelerini, sonra O'na tövbe etmelerini istedi.",
         "İnkârda direnenler onu yalanlamaya devam etti. Sonunda Allah'ın emri geldi. Kur'an'da farklı sûrelerde azap farklı kelimelerle anlatılır: şiddetli bir sarsıntı (A'râf, 91), korkunç bir ses (Hûd, 94) ve gölge gününün azabı (Şuarâ, 189). Tefsirciler bunları, aynı olayın farklı yönleri ya da ayrı safhaları olarak açıklarlar. Sabah olduğunda evlerinde diz çöküp kalmışlardı. Şuayb ve inananlar ise kurtuldu.",
         "Şuayb'ın kıssası, dinin yalnız ibadetten ibaret olmadığını, ticaretteki dürüstlüğün, adaletin ve başkalarının hakkına saygının da imanın tamamlayıcısı olduğunu gösterir.",
     ],
     "dersler": ["Ticarette dürüstlük dinin ayrılmaz parçasıdır.", "Ölçü ve tartıda adaleti gözetmek, hak yemekten kaçınmak gerekir.", "İman ile günlük hayat ve ahlâk birbirinden ayrılamaz.", "Hakkı söyleyene alay etmek ve baskı yapmak toplumu çöküşe götürür."]},
    {"id": "zekeriyya", "tur": "sure", "emoji": "🕊️", "ad": "Hz. Zekeriyyâ ve Hz. Yahyâ", "kaynak": "Meryem, 2-15; Âl-i İmrân, 37-41; Enbiyâ, 89-90",
     "ozet": [
         "Hz. Zekeriyyâ, İsrâiloğulları'nın peygamberlerindendi ve Beytülmakdis'te hizmet ederdi. Âl-i İmrân sûresine göre Meryem'in himayesini de o üstlenmişti. Zekeriyyâ, Meryem'in mihrabına her girişinde yanında, mevsimi olmayan rızıklar bulurdu. “Meryem, bu sana nereden?” diye sorunca, “O Allah katındandır; şüphesiz Allah dilediğine hesapsız rızık verir” cevabını alırdı (Âl-i İmrân, 37).",
         "Bu manzara Zekeriyyâ'nın yüreğine bir umut düşürdü. Yaşı ilerlemişti, saçı sakalı ağarmıştı, eşi de çocuk doğuramayan bir kadındı. Üstelik arkasından gelecek kimsenin, İsrâiloğulları'ndaki hizmetin ve peygamberliğin mirasını sürdürmeyeceği endişesini taşıyordu. Kur'an'ın anlatışına göre o, Rabbine gizli bir sesle yalvardı: “Rabbim! Kemiklerim zayıfladı, başım yaşlılıktan ağardı. Sana dua etmekte hiç mahrum kalmadım. Ardımdan gelecek yakınlarımdan endişeliyim; bana katından bir varis ver.” (Meryem, 3-6).",
         "Dua kabul edildi. Melekler Zekeriyyâ mihrapta namaz kılarken ona seslendi: Allah sana, Allah'tan bir kelimeyi tasdik edecek, efendi, iffetli ve salihlerden bir peygamber olan Yahyâ'yı müjdeliyor (Âl-i İmrân, 39). Bu ad daha önce kimseye verilmemişti (Meryem, 7).",
         "Zekeriyyâ şaşırdı; kendi durumu ve eşinin durumu düşünülünce bu çocuk nasıl olacaktı? Cevap şu oldu: Böyledir; Rabbin buyurdu ki “Bu bana kolaydır, daha önce sen hiçbir şey değilken seni de yaratmıştım.” (Meryem, 9). Zekeriyyâ bir alamet istedi. Ona verilen alamet, üç gün boyunca sağlıklı olduğu hâlde insanlarla konuşamamaktı; yalnız işaretle anlaşacaktı. Bu süre boyunca Rabbini çokça anıp sabah akşam tesbih etmesi istendi (Âl-i İmrân, 41).",
         "Yahyâ doğdu. Allah ona çocukken kitaba sıkı sarılmayı ve hikmeti verdi; katından bir yumuşaklık ve temizlik de bahşetti. O, takvalı, anne babasına iyi davranan, zorba ve asi olmayan bir kuldu. Allah ona şöyle selam eder: Doğduğu gün, öleceği gün ve diriltileceği gün ona selam olsun (Meryem, 12-15).",
         "Enbiyâ sûresinde Zekeriyyâ'nın duası kısaca şöyle hatırlatılır: “Rabbim, beni tek başıma bırakma; sen varislerin en hayırlısısın.” Allah onun duasına karşılık verdi, Yahyâ'yı bağışladı ve eşini ıslah etti. Çünkü onlar hayırlarda yarışır, umut ve korkuyla bize dua eder ve bize derin saygı duyarlardı (Enbiyâ, 89-90).",
         "Zekeriyyâ'nın kıssası, Allah'a yönelen kimsenin dualarının, görünür sebepler tükense bile karşılıksız kalmayacağını öğretir.",
     ],
     "dersler": ["Dua, umutsuz görünen yerde de kapıyı açar.", "Allah dilediğine dilediği gibi verir; sebepler O'nun elindedir.", "Anne babaya iyilik ve yumuşak huy peygamberlerin vasfıdır.", "Dua gizlice ve içtenlikle yapılabilir."]},
    {"id": "davud", "tur": "sure", "emoji": "🎶", "ad": "Hz. Dâvûd ve Câlût", "kaynak": "Bakara, 249-251; Sâd, 17-26; Sebe, 10-11",
     "ozet": [
         "Tâlût'un komutasındaki İsrâiloğulları ordusu, Câlût'un güçlü ordusuyla karşı karşıya geldi. Câlût, Kur'an'a göre zorba bir kumandandı ve ordusu çok daha kalabalık ve donanımlıydı. Tâlût'un yanındaki Müminler arasında bir de genç Dâvûd vardı. Savaş yaklaşınca bazıları “Bugün bizim Câlût'a ve ordusuna gücümüz yetmez” dedi. Allah'a kavuşacaklarını bilenler ise şöyle dedi: “Nice küçük topluluk, Allah'ın izniyle nice büyük topluluğa galip gelmiştir. Allah sabredenlerle beraberdir.” (Bakara, 249).",
         "Savaş meydanına çıkınca müminler şöyle dua etti: “Rabbimiz, üzerimize sabır yağdır, ayaklarımızı sabit kıl ve kâfir topluluğa karşı bize yardım et.” (Bakara, 250). Allah'ın izniyle düşman bozguna uğradı. Dâvûd da Câlût'u öldürdü (Bakara, 251). Tefsirlerde onun sapan ve taşla bunu yaptığı rivayet edilir; bu ayrıntı Kur'an'da değil, tefsir kaynaklarındadır.",
         "Allah daha sonra Dâvûd'a mülk ve hikmet verdi, dilediği şeyleri öğretti (Bakara, 251). Ona Zebûr'u indirdi (Nisâ, 163). Kur'an, onu güçlü ve Allah'a çok yönelen bir kul olarak över: “Kulumuz Dâvûd'u an; o eli kuvvetli, hep Allah'a yönelen biriydi.” (Sâd, 17). Dağlar ve kuşlar onunla birlikte akşam sabah Allah'ı tesbih ederdi (Sâd, 18-19).",
         "Allah ona ayrıca demiri yumuşatma bilgisini verdi. Böylece geniş zırhlar yapar, halkaları ölçülü örerdi (Sebe, 10-11). Peygamberimiz'in bildirdiğine göre Dâvûd (a.s.) kendi elinin emeğiyle yemek yerdi (Buhârî, Büyû 15). Devlet başkanı olmasına rağmen çalışıp kazanmayı terk etmemişti.",
         "Dâvûd aynı zamanda hüküm veren bir peygamberdi. Sâd sûresinde, mihrabına tırmanan iki davacı anlatılır; Dâvûd onların arasında hüküm verdikten sonra bunun kendisi için bir imtihan olduğunu anlayıp Rabbinden bağışlanma diledi, secdeye kapandı ve Allah'a yöneldi. Allah onu bağışladı ve ona yakınlık ve güzel bir dönüş yeri olduğunu bildirdi (Sâd, 21-25). Sonra ona şöyle buyruldu: “Ey Dâvûd, seni yeryüzünde halife yaptık; insanlar arasında hakla hükmet, nefsin arzusuna uyma.” (Sâd, 26).",
         "Peygamberimiz ona dair şöyle buyurmuştur: Allah katında oruçların en sevimlisi Dâvûd'un orucudur; bir gün tutar, bir gün tutmazdı. Namazların en sevimlisi de Dâvûd'un namazıdır; gecenin yarısında uyur, üçte birinde kalkar, altıda birinde yine uyurdu (Buhârî, Teheccüd 7).",
         "Dâvûd'un hayatı, hem sayıca az ama imanlı bir topluluğun zaferini hem de güç ve iktidar sahibi birinin Allah'a kulluk, adalet ve emekle nasıl yaşayabileceğini gösterir.",
     ],
     "dersler": ["Çokluk değil, iman, sabır ve tevekkül zafer getirir.", "Helâl kazanç ve el emeği değerlidir; yetki makamı bunu küçültmez.", "Hüküm verirken nefse değil hakka uymak gerekir.", "Hata fark edilince tövbe ve secde ile Allah'a dönmek."]},
    {"id": "talut", "tur": "sure", "emoji": "👑", "ad": "Tâlût'un Seçilmesi", "kaynak": "Bakara, 246-249",
     "ozet": [
         "Mûsâ'dan sonra İsrâiloğulları'nın ileri gelenleri, kendi zamanlarındaki bir peygambere gelip şöyle dediler: “Bize bir hükümdar, yani bir komutan tayin et ki Allah yolunda savaşalım.” Peygamber ise onların sözlerinin arkasında duramayabileceklerinden kuşku duydu: “Savaş size farz kılınırsa savaşmayacağınızdan korkarım.” Onlar bunun üzerine yurtlarından ve çocuklarından sürülmüş olmalarını hatırlatıp savaşmak istediklerini söylediler (Bakara, 246). Tefsirlerde bu peygamberin Şemûil (Samuel) olduğu rivayet edilir.",
         "Savaş yazılınca, birkaç kişi dışında hepsi arkasını döndü. Allah ise onlara Tâlût'u hükümdar tayin ettiğini bildirdi. Onlar bunu hemen kabul etmedi: “Biz hükümdarlığa ondan daha layığız, hem ona mal bakımından da bol imkân verilmedi” dediler (Bakara, 247). Peygamber şöyle cevap verdi: Allah onu sizin üzerinize seçti; ona ilimde ve bedende üstünlük verdi. Allah mülkünü dilediğine verir (Bakara, 247).",
         "Kavmin istediği bir alâmet vardı. Peygamber onlara Tâlût'un hükümdarlığının alâmeti olarak, içinde Rablerinden bir huzur ve sükûnet bulunan, Mûsâ ve Hârûn hanedanının bıraktıklarından bir kalıntıyı taşıyan tabutun melekler tarafından getirilmesini bildirdi (Bakara, 248). Tefsirlerde “tabût”un, içinde kutsal emanetlerin bulunduğu bir sandık olduğu belirtilir.",
         "Tâlût ordusuyla yola çıkınca onlara şöyle dedi: “Allah sizi bir ırmakla imtihan edecek. Kim ondan içerse benden değildir; kim tatmazsa bendendir. Yalnız eliyle bir avuç alan müstesna.” Bu, sabırlarının ve itaatlerinin sınavıydı. Çoğu, ırmaktan doyasıya içti; yalnız pek azı sınavı geçti (Bakara, 249).",
         "Tâlût ve onunla birlikte iman edenler ırmağı geçince, “Bugün bizim Câlût'a ve ordusuna gücümüz yetmez” dediler. Allah'a kavuşacaklarını bilenler ise şöyle cevap verdi: “Nice küçük topluluk, Allah'ın izniyle nice büyük topluluğa galip gelmiştir.” (Bakara, 249). Sonrasında, Dâvûd'un Câlût'u öldürmesi anlatılır.",
         "Kıssa, liderliğin soy ve servetle değil, ilim, yetenek ve güçle ilgili olduğunu öğretir. Aynı zamanda itaatin ve sabrın, zor zamanlarda sınanacağını hatırlatır. Peygamberimiz'in Bedir ehlinin sayısı için de, Tâlût'la ırmağı geçenlerin sayısı kadar olduğunu bildirdiği rivayeti (üç yüz on küsur) sahih hadis kaynaklarında yer alır (Buhârî, Megâzî 4).",
     ],
     "dersler": ["Üstünlük mal ile değil, ilim ve güç ile ölçülür.", "İtaat ve sabır imtihanla belli olur.", "Önder seçimi Allah'ın hikmetine ve liyakate göre yapılır.", "Az ama sabırlı olanlar çoğu yenebilir."]},
    {"id": "uhdud", "tur": "sure", "emoji": "🔥", "ad": "Ashâb-ı Uhdûd", "kaynak": "Burûc, 4-8",
     "ozet": [
         "Burûc sûresi, “Hendek sahipleri kahrolsun” anlamındaki ayetlerle bir olayı anar. Ayetlere göre bu insanlar, yakıtı bol ateşle dolu hendekler kazmış, onların başında oturmuşlardı ve müminlere yaptıklarına şahit oluyorlardı. Onlara kızmalarının tek sebebi, müminlerin üstün ve övülmeye layık olan Allah'a iman etmeleriydi (Burûc, 4-8).",
         "Bu olayın ayrıntıları Kur'an'da verilmez; yalnız zalimlerin müminleri ateşle cezalandırdığı bildirilir. Hadis kaynaklarında ise ayrıntılı bir rivayet bulunur. Müslim'in (Zühd 73) naklettiği hadise göre eski bir dönemde bir kral, bir büyücü ve bir kâhini vardı. Büyücü yaşlanınca kral ona bir genç gönderdi ki ona büyüyü öğretsin.",
         "Genç, yolda bir rahibin yanından geçerken onun anlattıklarını da dinlemeye başladı ve imana yöneldi. Rivayete göre Allah'ın izniyle hastaları iyileştirdi, doğuştan körleri ve alacalıları şifaya kavuşturdu. Kralın gözü kör olan bir yakını da onun duasıyla iyileşti ve “Rabbim Allah'tır” dedi. Bunun üzerine kral, o adamı ve rahibi cezalandırdı. Genci ise defalarca öldürmeye çalıştı; ancak Allah onu korudu.",
         "Sonunda genç, kendisini öldürmenin yolunu kendisi söyledi: Halkı bir yere toplayıp “Gencin Rabbinin adıyla” diyerek ona ok atılacaktı. Öyle yaptılar ve genç öldü. Bunu gören halk bir ağızdan “Biz gencin Rabbine iman ettik” dedi. Kral, durumdan telaşa kapıldı. Emri üzerine yolların ağızlarında hendekler kazıldı, ateşler yakıldı; kim imanından dönmezse içine atılacaktı.",
         "Rivayete göre bir kadın, kucağında çocuğuyla ateşe atılmaktan çekindi. Bebek konuşup ona şöyle dedi: “Anneciğim, sabret, çünkü sen hak üzeresin.” Bu hadis tefsir kaynaklarında Uhdûd olayı bağlamında anılır. Bazı müfessirler ise olayın başka toplumlarda ve zamanlarda geçtiğine dair farklı rivayetler aktarır; bu yüzden olayın yeri ve zamanı konusunda kesin bir hüküm verilmez.",
         "Kur'an, zulmedenlerin lânete uğradığını, müminler için ise altlarından ırmaklar akan cennetler bulunduğunu bildirir ve bunu “büyük kurtuluş” diye niteler (Burûc, 11). Allah'ın, her şeye şahit olduğu da vurgulanır (Burûc, 9).",
     ],
     "dersler": ["İman uğruna sabretmek en büyük kazançtır.", "Zulüm sonsuza kadar sürmez; Allah her şeye şahittir.", "Müminler zorluklarda bile imanından ödün vermez.", "Kesin olmayan ayrıntıları rivayet diye aktarmak gerekir."]},
    {"id": "sebe", "tur": "sure", "emoji": "🌾", "ad": "Sebe Halkı ve Sel", "kaynak": "Sebe, 15-19",
     "ozet": [
         "Sebe halkı, Yemen'de yaşayan, refah içindeki bir topluluktu. Kur'an'a göre onların yurtlarında Allah'ın işaretleri vardı: sağdan ve soldan iki bahçe. Onlara şöyle buyruldu: “Rabbinizin rızkından yiyin ve O'na şükredin. Güzel bir belde ve çok bağışlayan bir Rab!” (Sebe, 15).",
         "Bölge, bereketiyle ve güvenli yollarıyla tanınıyordu. Köylerin arası öyle yakın ve güvenliydi ki yolcular geceleri de gündüzleri de korkmadan dolaşabiliyordu. “Oralarda geceleri ve gündüzleri emniyet içinde yürüyün” denmişti (Sebe, 18). Tarihçiler, Sebe'nin Me'rib şehrinde büyük bir baraj bulunduğunu ve bölgenin tarım ile ticaretle zenginleştiğini aktarır.",
         "Ancak halk, bu nimetlere şükretmek yerine yüz çevirdi. Hatta güvenlik ve yakınlık yerine daha uzun ve zorlu yolculukları isteyerek, “Rabbimiz, yolculuklarımızın arasını uzat” dediler. Böylece kendi kendilerine zulmettiler (Sebe, 19). Kur'an, nankörlüklerinin bu noktaya vardığını bildirir.",
         "Bunun üzerine Allah onlara Arim selini gönderdi (Sebe, 16). “Arim” kelimesini müfessirler, baraj anlamında ya da sel ve şiddetli akıntı anlamında açıklamışlardır. Tefsirlerde, barajın yıkıldığı ve suların ekinleri ve bahçeleri götürdüğü anlatılır; barajın yıkılışının ayrıntıları ise tarihî rivayetlere dayanır, kesin değildir.",
         "Allah onların iki bahçesini, acı yemişli, ılgın ve az miktarda sidir ağacı bulunan iki bahçeye çevirdi (Sebe, 16). Bu, nankörlüklerinin karşılığıydı; Allah, ancak nankörleri cezalandırır. Sonunda halk dağıldı; Arap dilinde “Sebe halkı gibi dağıldılar” sözü, bir topluluğun darmadağın oluşunu anlatan atasözü hâline geldi (Sebe, 19).",
         "Sebe kıssası, nimetin sürekli olmadığını, ancak şükürle korunup artacağını gösterir. Allah'ın verdiği bolluk ve güven, bir imtihandır; bu imtihanda sabreden ve şükreden kimseler için kıssada önemli ibretler vardır (Sebe, 19).",
     ],
     "dersler": ["Nimet şükürle artar, nankörlükle kaybolur.", "Güvenlik ve bolluk sonsuz değildir; Allah'ın bir lütfudur.", "Bereketi şükürle korumak gerekir.", "Geçmiş toplumların yurtları bize ibrettir."]},
    {"id": "bahce", "tur": "sure", "emoji": "🍇", "ad": "Bahçe Sahipleri", "kaynak": "Kalem, 17-33",
     "ozet": [
         "Kalem sûresinde Allah, Mekke halkını bir imtihanla uyarırken “Bahçe sahipleri” örneğini verir: “Biz onları, bahçe sahiplerini sınadığımız gibi sınadık.” (Kalem, 17). Bu bahçenin sahibi, babaları olan bir adamdı ve bahçenin hasadından yoksullara pay verirdi. Rivayetlere göre hasat sırasında muhtaçlara bırakılan bu pay, bahçeyi bereketli kılıyordu.",
         "Baba vefat edince bahçe oğullarına kaldı. Onlar, babalarının yoksullara verdiği payı kendileri vermek istemedi. Aralarında şöyle konuştular: Sabah erken kalkıp meyveleri toplayalım, yoksullar fark etmeden hasadı bitirelim. Kur'an, bu niyetlerini şöyle anlatır: “Sabahleyin erkenden, onu mutlaka devşireceklerine yemin ettiler; ama istisna yapmadılar.” (Kalem, 17-18). Yani “inşallah, Allah dilerse” demediler.",
         "Onlar uyurken, Rabbinden bir âfet bahçenin üzerine dolaştı ve bahçeyi simsiyah, kesilmiş ekin gibi bıraktı (Kalem, 19-20). Sabah olunca birbirlerine seslendiler: “Eğer devşirecekseniz ekininize erken gidin.” Gizlice, yoksulların yanlarına gelmemesi için fısıldaşarak yola çıktılar: “Bugün bahçeye hiçbir yoksul girmesin!” (Kalem, 21-24). Güçlü olduklarına inanarak, engelleyebileceklerini düşünerek yürüdüler.",
         "Bahçeyi görünce hayretle şöyle dediler: “Biz herhâlde yolumuzu şaşırdık.” Ardından hakikati anladılar: “Hayır, biz mahrum bırakıldık.” (Kalem, 26-27). İçlerinden en makul olanı şöyle dedi: “Ben size ‘Rabbinizi tesbih etseniz olmaz mı?’ dememiş miydim?” (Kalem, 28). Bunun üzerine hepsi “Rabbimizi tesbih ederiz, biz gerçekten zalimlermişiz” diyerek birbirini suçlamaya başladılar (Kalem, 29-30).",
         "Sonunda şöyle yalvardılar: “Yazıklar olsun bize, biz azgın kimselermişiz. Umulur ki Rabbimiz bize bunun yerine daha hayırlısını verir; biz Rabbimize yöneliyoruz.” (Kalem, 31-32). Müfessirlerin bir kısmı, onların bu içten tövbesi sayesinde Allah'ın daha güzelini verdiğini aktarır; ancak Kur'an bunu açıkça bildirmez, yalnızca ümit ifade eder.",
         "Kur'an kıssayı şu cümleyle bağlar: “İşte azap böyledir. Ahiret azabı ise daha büyüktür, keşke bilselerdi.” (Kalem, 33). Bu kıssa, nimetin sahibinin Allah olduğunu, yoksulun nimette hakkı bulunduğunu ve işlerimizi “inşallah” diyerek Allah'a bırakmamız gerektiğini öğretir.",
     ],
     "dersler": ["Yoksulun hakkını vermek nimeti korur.", "Plan yaparken “inşallah” demek ve Allah'a güvenmek.", "Açgözlülük ve cimrilik nimetin kaybına yol açar.", "Hata anlaşılınca hemen tövbe etmek."]},
    {"id": "ikibahce", "tur": "sure", "emoji": "🏡", "ad": "İki Bahçe Sahibi", "kaynak": "Kehf, 32-44",
     "ozet": [
         "Kehf sûresi, Allah'ın iki kişiyle ilgili bir örnek verdiğini anlatır. Bunlardan birine iki üzüm bağı verilmişti; çevresini hurma ağaçlarıyla çevirmiş, ikisinin arasında ekin yetiştirmişti. İki bahçe de ürününü eksiksiz verdi, aralarından bir ırmak da akıyordu (Kehf, 32-33). Adamın ayrıca başka gelirleri de vardı.",
         "Bir gün adam, arkadaşıyla konuşurken ona şöyle dedi: “Ben malca senden daha çok, adamca daha güçlüyüm.” Sonra, kendine zulmederek bahçesine girdi ve şöyle dedi: “Bunun hiçbir zaman yok olacağını sanmıyorum. Kıyametin kopacağını da sanmıyorum; olur da Rabbime döndürülürsem, mutlaka bundan daha iyi bir yer bulurum.” (Kehf, 34-36). Böylece mal ve gücüyle övündü ve ahireti inkâr eder gibi konuştu.",
         "Yoksul arkadaşı ise ona şöyle cevap verdi: “Seni topraktan, sonra bir damla sudan yaratıp sonra seni bir adam kılan Rabbini inkâr mı ediyorsun? Ama bana gelince, O, Allah'tır, benim Rabbimdir; ben Rabbime hiçbir şeyi ortak koşmam.” Ardından bahçesine girerken ne demesi gerektiğini hatırlattı: “Bahçene girdiğinde, ‘Mâşâallâh, lâ kuvvete illâ billâh (Allah ne dilerse olur, güç yalnız Allah'tandır)’ deseydin ya!” (Kehf, 37-39).",
         "Yoksul adam, Allah'ın kendisine, o adamın bahçesinden daha hayırlısını verebileceğini; onun bahçesine gökten bir âfet gönderebileceğini de söyledi (Kehf, 40-41). Nitekim öyle oldu. Adamın meyvelerini bir felâket kuşattı. O sabah, bahçeye harcadığı şeye bakıp ellerini ovuşturur oldu. Bahçe, çardaklarının üzerine yıkılmıştı. Pişmanlıkla şöyle diyordu: “Keşke Rabbime hiç kimseyi ortak koşmasaydım.” (Kehf, 42).",
         "Ona yardım edecek bir topluluk da çıkmadı; Allah'a karşı kendini savunacak gücü de yoktu (Kehf, 43). Kur'an bu bölümü şu hatırlatmayla bağlar: Orada yardım ancak Allah'a aittir ve O, ödül bakımından da sonuç bakımından da en hayırlısıdır (Kehf, 44).",
         "Bu örnekten sonra ayetlerde dünya hayatı, yağmurun inip bitkileri yeşertmesine, sonra onların kuruyup rüzgârlarla savrulmasına benzetilir (Kehf, 45). Mal ve evlatlar dünya hayatının süsüdür; kalıcı olan salih ameller ise Rabbinin katında sevap bakımından daha hayırlıdır (Kehf, 46).",
         "İki bahçe kıssası, nimeti görünce kibirlenmek yerine Allah'ı anıp şükretmenin gerektiğini öğretir.",
     ],
     "dersler": ["Mal ile övünmek insanı gaflete düşürür.", "Nimeti görünce “Mâşâallâh, lâ kuvvete illâ billâh” demek.", "Yoksul olsa da imanlı kişinin sözü hikmetlidir.", "Kalıcı olan, salih ameldir; dünya malı geçicidir."]},
    {"id": "uzeyir", "tur": "sure", "emoji": "🫏", "ad": "Yüz Yıl Uyuyan Kişi", "kaynak": "Bakara, 259",
     "ozet": [
         "Bakara sûresinde, ölümden sonra dirilişi gösteren bir olay anlatılır: “Yahut şu kimse gibisini görmedin mi; evlerinin duvarları çökmüş, harap olmuş bir kasabadan geçmişti.” Adam şöyle düşündü: “Allah burayı ölümünden sonra nasıl diriltecek?” (Bakara, 259). Bu sorusu inkâr değil, hayret ve merak ifadesiydi.",
         "Allah onu yüz yıl ölü tuttu, sonra diriltti ve sordu: “Ne kadar kaldın?” Adam: “Bir gün veya bir günün bir kısmı kadar kaldım” dedi. Allah buyurdu: “Hayır, yüz yıl kaldın. Şimdi yiyeceğine ve içeceğine bak, hiç bozulmamış. Bir de eşeğine bak. Seni insanlara bir delil kılalım diye. Şu kemiklere bak, onları nasıl birleştirip sonra et giydiriyoruz.” (Bakara, 259).",
         "Adam bu manzarayı görünce açıkça anladı ve şöyle dedi: “Allah'ın her şeye gücü yettiğini biliyorum.” Böylece gözüyle gördüğü olaydan, diriliş gücünün hakikatini ilimle kavramış oldu.",
         "Bu kişinin kim olduğu Kur'an'da belirtilmez. Tefsirlerde Üzeyir ya da Armiya gibi farklı isimler rivayet edilir; ayrıca kasabanın da Kudüs olduğu söylenir. Fakat bunlar kesin değildir. Kur'an yalnızca olayın özünü ve ibretini bildirir. Bu yüzden adının veya yerinin önemi yoktur; ayetin vurguladığı şey Allah'ın gücüdür.",
         "Olayın en dikkat çekici yönü, zamanın akışının farklı şeylerde farklı işlemesidir: Yiyecek ve içecek bozulmadan kaldı, ama eşek yüz yıl geçmişçesine kemiklere dönmüştü. Böylece Allah'ın dilediği şeyi dilediği gibi koruyup değiştirebildiği gösterildi.",
         "Aynı sûrede İbrâhim'in dört kuş olayı ve inek olayı da ölümden sonra diriliş delilleri olarak geçer. Bütün bu örnekler, ahirette dirilişin Allah için kolay olduğunu öğretir.",
         "Diriliş inancı, iman esaslarından biridir. Bu kıssa, aklın hayret ettiği bir konuda Allah'ın kudretine güvenmenin, aynı zamanda insana düşünüp ibret almayı öğrettiğini gösterir.",
     ],
     "dersler": ["Allah her şeye kâdirdir.", "Diriliş, ibretle ve delille de anlaşılır.", "Hayret ve merak, inkâr değildir; delille cevaplanır.", "Kur'an'da adı bildirilmeyen kişiyi kesin biçimde belirlemeye gerek yoktur."]},
    {"id": "dortkus", "tur": "sure", "emoji": "🕊️", "ad": "İbrâhim ve Dört Kuş", "kaynak": "Bakara, 260",
     "ozet": [
         "Bakara sûresinde Hz. İbrâhim'in Rabbine bir isteği anlatılır: “Rabbim, ölüleri nasıl diriltirsin bana göster!” Allah ona sordu: “İnanmadın mı?” İbrâhim şöyle cevap verdi: “Evet inandım, ama kalbim yatışsın diye.” (Bakara, 260). Buradaki soru şüpheden değil, “görerek iman”ın huzurunu istemekten doğmuştur. Müfessirler, buna “ilme'l-yakîn”den “ayne'l-yakîn”e geçmek istemek derler.",
         "Allah ona şöyle buyurdu: “Kuşlardan dört tane al, onları kendine alıştır (yanına çek). Sonra her dağın üzerine onlardan bir parça koy, sonra onları çağır; koşarak sana gelirler. Bil ki Allah mutlak güç sahibidir, hüküm ve hikmet sahibidir.” (Bakara, 260).",
         "İbrâhim bu emri yerine getirdi. Kuşları aldı, onlarla öylesine yakınlık kurdu ki onları tanır ve çağrısına gelir oldular. Sonra parçalarını ayırıp çevredeki dağların üzerine koydu. Daha sonra onları çağırdı ve Allah'ın izniyle kuşlar canlanıp koşarak ona geldiler. Bu dirilişin görülmesi, İbrâhim'in kalbine huzur verdi.",
         "Kur'an'da kuşların cinsi belirtilmez. Tefsirlerde horoz, tavus, karga, güvercin gibi isimler rivayet edilir; dağların sayısı ve kuşların parçalara ayrılma biçimi konusunda da farklı görüşler vardır. Bunlar kesin değildir. Ayet yalnız dört kuşu, onların alıştırılmasını ve çağrıya koşarak gelişini bildirir.",
         "Peygamberimiz (s.a.v.), bu ayet hakkında şöyle buyurmuştur: “Biz şüphe etmeye İbrâhim'den daha lâyık değiliz. O, ‘Rabbim ölüleri nasıl diriltirsin bana göster’ dedi.” (Buhârî, Enbiyâ 11; Müslim, Îmân 238). Bu hadis, İbrâhim'in sorusunun şüphe anlamına gelmediğini, ona karşı gösterilmesi gereken saygıyı bildirir.",
         "Bu kıssa, kalbin huzura ermek için delil istemenin yanlış olmadığını, Allah'ın da kuluna bu yolda ihtiyaç duyduğu delili gösterdiğini öğretir. Ayrıca ölümden sonra dirilişin, Allah'ın kudreti karşısında hiç de zor olmadığını gösterir.",
     ],
     "dersler": ["Kalp huzuru için delil istemek makbuldür.", "Allah dilediğini diriltir; ölümden sonra diriliş haktır.", "Peygamberlerin sorularını şüphe diye yorumlamamak.", "İman, görerek de pekişir."]},
    {"id": "inek", "tur": "sure", "emoji": "🐄", "ad": "Sığır (İnek) Olayı", "kaynak": "Bakara, 67-73",
     "ozet": [
         "Bakara sûresinin adı, İsrâiloğulları'nın başından geçen bir sığır (inek) olayından gelir. Mûsâ zamanında bir cinayet işlenmişti ama katil bilinmiyordu. Her taraf birbirini suçluyordu. Kur'an'a göre Allah, olayı ortaya çıkarmak için bir mucize gösterdi (Bakara, 72-73).",
         "Mûsâ kavmine şöyle dedi: “Allah size bir sığır kesmenizi emrediyor.” Onlar alay eder gibi, “Bizimle eğleniyor musun?” dediler. Mûsâ ise “Cahillerden olmaktan Allah'a sığınırım” cevabını verdi (Bakara, 67). Emri hemen yapmak yerine sorular sormaya başladılar.",
         "Önce “Rabbine dua et de, bize bunun nasıl bir sığır olduğunu açıklasın” dediler. Cevap geldi: Ne yaşlı ne de genç, bu ikisi arasında orta yaşlı bir sığırdır; emrolunduğunuzu yapın (Bakara, 68). Sonra rengini sordular: Parlak sarı, bakanları sevindiren bir renkte olacaktı (Bakara, 69). Daha sonra tekrar “Bize ayırt edici özelliğini de açıkla, çünkü sığırlar bize birbirine benzer göründü” dediler; cevap şöyle geldi: Ne toprağı sürmek için boyunduruğa koşulmuş, ne de ekini sulayan, kusursuz ve alacası olmayan bir sığır (Bakara, 70-71).",
         "Böylece sorular arttıkça aranan sığırın özellikleri daraldı ve emir zorlaştı. Sonunda “Şimdi gerçeği getirdin” diyerek sığırı buldular ve neredeyse yapamayacaklardı ama sonunda kestiler (Bakara, 71). Müfessirler, tarif edilen sığırı bulmanın zor olduğunu, bu yüzden pahalı ödemeler yapıldığını rivayet ederler; ancak bu ayrıntılar Kur'an'da yoktur.",
         "Allah, bu sığırın bir parçasıyla ölüye vurulmasını emretti. Ölü canlanıp katilin kim olduğunu söyledi, böylece cinayet çözüldü. Kur'an şöyle bildirir: “İşte Allah ölüleri böyle diriltir ve akıl edesiniz diye âyetlerini size gösterir.” (Bakara, 73). Ölünün katili hangi sözle belirttiği ve hangi parçaya vurulduğu konusunda ayet bir şey bildirmez.",
         "Bu kıssa, Allah'ın emirlerini gereksiz sorularla zorlaştırmamak gerektiğini hatırlatır. Peygamberimiz de ümmetine, kendilerinden öncekilerin çok soru sormaları ve peygamberlerine muhalefet etmeleri yüzünden helâk olduklarını hatırlatarak bu konuda uyarmıştır (Müslim, Hac 412). Kıssa ayrıca ölümden sonra dirilişin açık bir delilidir.",
     ],
     "dersler": ["Emirleri gereksiz soru ve ayrıntıyla zorlaştırmamak.", "Hak er geç ortaya çıkar.", "Allah ölüleri diriltmeye kâdirdir.", "Emre hemen uymak, itaatin güzelliğidir."]},
    {"id": "buzagi", "tur": "sure", "emoji": "🐮", "ad": "Altın Buzağı Olayı", "kaynak": "A'râf, 148-154; Tâhâ, 85-98",
     "ozet": [
         "Mûsâ ve İsrâiloğulları, Firavun'dan kurtulup denizi geçtikten sonra Sina bölgesine ulaştı. Allah, Mûsâ'ya Tevrat'ı vermek için Tûr dağında otuz gece, sonra on geceyle tamamlanan toplam kırk gece sözleşti (A'râf, 142). Mûsâ giderken kardeşi Hârûn'a şöyle dedi: “Kavmimin içinde benim yerime geç, onları ıslah et, bozguncuların yoluna uyma.” (A'râf, 142).",
         "Mûsâ'nın yokluğunda Sâmirî adlı kişi, kavmin taktığı süs eşyalarından yaptığı bir buzağı heykelini ortaya çıkardı. Kur'an'a göre heykelin böğürür gibi bir sesi vardı (A'râf, 148; Tâhâ, 88). Sâmirî ve ona uyanlar, “İşte sizin ilahınız ve Mûsâ'nın da ilahı budur” dedi. Halbuki bu heykel onlara bir söz söylemiyor, ne zarar ne yarar verebiliyordu (Tâhâ, 88-89).",
         "Hârûn, onları daha en başından uyardı: “Ey kavmim! Siz bununla ancak imtihana tabi tutuldunuz. Sizin Rabbiniz Rahmân'dır; bana uyun ve emrime itaat edin.” Onlar ise “Mûsâ bize dönünceye kadar buna tapmaya devam edeceğiz” dediler (Tâhâ, 90-91).",
         "Mûsâ öfkeli ve üzgün olarak kavmine döndü. Elindeki levhaları yere bıraktı, kardeşinin saçını tutup kendine çekti. Hârûn şöyle cevap verdi: “Ey anamın oğlu! Kavim beni zayıf buldu, neredeyse beni öldürüyorlardı. Düşmanları bana güldürme, beni zalimlerle bir tutma.” (A'râf, 150). Mûsâ Rabbine dua etti: “Rabbim, beni ve kardeşimi bağışla ve bizi rahmetine kat.” (A'râf, 151). Sâmirî'ye de “Senin işin ne oldu?” diye sorgu çekti; Sâmirî, elçinin izinden bir avuç alıp onu heykele attığını, nefsinin kendisine böyle güzel gösterdiğini söyledi (Tâhâ, 95-96).",
         "Mûsâ ona şöyle dedi: “Defol! Hayatın boyunca ‘Bana dokunmayın’ diyeceksin.” Ve onun tapılan şeyinin yakılıp denize savrulacağını, ilahlarının yalnız Allah olduğunu, O'nun ilmi her şeyi kuşattığını bildirdi (Tâhâ, 97-98). Ayetlerde buzağının nasıl yakıldığı ya da yok edildiği ayrıca teferruatlandırılmaz.",
         "Bakara sûresinde kavmin tövbesi anlatılır: Kendilerine zulmettiklerini anlayınca Mûsâ onlara kendi aralarında bir arınma yolu emretti; Allah da tövbelerini kabul etti (Bakara, 54). Tefsirlerde bu arınmanın nasıl gerçekleştiği konusunda farklı rivayetler vardır. Kur'an ise yalnızca Allah'ın bağışladığını ve “Belki şükredersiniz” dediğini bildirir.",
         "Bu kıssa, görünüşe kapılıp akıl ve nimet karşısında sapmaya karşı bir uyarıdır. Aynı zamanda kuldan her zaman tövbe ile dönmesi beklendiğini, Allah'ın kapısının açık olduğunu hatırlatır.",
     ],
     "dersler": ["Putperestlik akıl ve nimet karşısında bir sapkınlıktır.", "Tövbe kapısı daima açıktır.", "Hak yolunda kalmak, kalabalığa uymaktan önemlidir.", "Önder yokken de sorumluluğu korumak."]},
    {"id": "maide", "tur": "sure", "emoji": "🍞", "ad": "Havârîlerin İstediği Sofra", "kaynak": "Mâide, 112-115",
     "ozet": [
         "Mâide sûresinin son bölümlerinden biri, Hz. Îsâ'nın havârileriyle ilgili bir olayı anlatır. Havârîler, Îsâ'nın en yakın destekçileri ve ona iman edenlerdi. Bir gün şöyle dediler: “Ey Meryem oğlu Îsâ! Rabbin bize gökten bir sofra indirebilir mi?” (Mâide, 112).",
         "Îsâ, onlara bu isteğin yersiz olduğunu ve Allah'tan korkmaları gerektiğini hatırlattı: “Eğer müminler iseniz Allah'tan korkun.” Havârîler ise isteklerinin sebeplerini sıraladılar: “Biz ondan yemek, kalplerimizin yatışması, senin bize doğru söylediğini bilmemiz ve buna şahit olanlardan olmamız istiyoruz.” (Mâide, 113).",
         "Bunun üzerine Îsâ şöyle dua etti: “Allah'ımız, Rabbimiz! Bize gökten bir sofra indir ki, bizim için, öncemiz ve sonramız için bir bayram ve senden bir alâmet olsun. Bizi rızıklandır, sen rızık verenlerin en hayırlısısın.” (Mâide, 114).",
         "Allah şöyle cevap verdi: “Şüphesiz ben onu size indireceğim. Ama bundan sonra sizden kim inkâr ederse, ben ona âlemlerden hiç kimseye etmediğim bir azap ederim.” (Mâide, 115). Yani mucize geldikten sonra inkâr etmek çok daha ağır bir sorumluluk doğuracaktı.",
         "Kur'an, sofranın indirilip indirilmediğini ya da içinde ne olduğunu açıkça bildirmez; yalnızca Allah'ın sözünü aktarır. Tefsirlerde sofranın indiği, üzerinde balık, ekmek gibi yiyecekler bulunduğu yönünde farklı rivayetler vardır. Bazı âlimler ise havârîlerin Allah'ın uyarısından korkarak isteklerinden vazgeçtiğini söylemiştir. Bu konularda kesin bir hüküm verilmemiştir; kesin olan, ayetin ibretidir.",
         "Bu kıssa, Allah'tan mucize istemenin, onun sonucunda sorumluluğu da artıracağını öğretir. Mucizeyi görüp inkâr edenin durumu, görmeyenden daha ağırdır. Ayrıca sofra, Allah'ın rızık verici olduğunu hatırlatır: Nimet geldiğinde şükür, bir bayram gibi kutlanmalıdır.",
         "Îsâ'nın duasındaki “bayram” sözü, nimetin şükürle karşılanması gerektiğini ifade eder. Yani rızık yalnız yenip içilecek bir şey değil, Allah'a şükür vesilesidir.",
     ],
     "dersler": ["Mucize isteyenin sorumluluğu da büyür.", "Nimetin şükrü gerekir.", "Rızık veren yalnız Allah'tır.", "İman, delille olduğu kadar kalp huzuruyla da pekişir."]},
    {"id": "asiye", "tur": "sure", "emoji": "🌹", "ad": "Firavun'un Eşi Âsiye", "kaynak": "Tahrîm, 11",
     "ozet": [
         "Tahrîm sûresinin sonunda Allah, müminlere örnek olarak iki kadını anar. Birincisi Firavun'un eşi, ikincisi İmrân kızı Meryem'dir. Firavun, Kur'an'da yeryüzünde azgınlaşan, kendisini ilah ilan eden zorbadır. Eşi Âsiye ise Allah'a iman etmişti (Tahrîm, 11).",
         "Âsiye, sarayın ihtişamı ve eşinin zulmü içinde yaşadı. Hadislerde adı verilmiştir: Peygamberimiz, Âsiye'yi kadınlarının en üstünlerinden biri olarak anmıştır (Buhârî, Enbiyâ 32). Kur'an, onun adını anmaz, yalnız “Firavun'un karısı” der.",
         "Âsiye'nin yaşadığı ilk olay, Mûsâ'nın nehirde sandık içinde bulunmasıdır. Kasas sûresine göre Firavun'un ailesi onu sandıktan çıkardı ve Âsiye, “Bu benim için de senin için de gözümün nurudur, onu öldürmeyin; belki bize yararı dokunur, ya da onu evlat ediniriz” dedi (Kasas, 9). Böylece Mûsâ onun himayesinde büyüdü. Bu, Allah'ın takdirinin ne kadar ince işlediğini gösterir.",
         "Kur'an'daki dua şöyledir: “Rabbim! Bana katında, cennette bir ev yap; beni Firavun'dan ve onun işlediği kötülüklerden kurtar, beni zalim topluluktan da kurtar.” (Tahrîm, 11). Dikkat çeken yön, onun evinin “cennette” istenmesidir; yani dünyadaki saray ona yetmez, asıl yurdu ahiret olarak görür.",
         "Âsiye'nin Firavun tarafından eziyet edildiği ve şehit edildiği yönünde rivayetler vardır; ancak bunların ayrıntıları sahih ve kesin değildir. Kur'an yalnızca onun imanını, duasını ve örnek oluşunu bildirir.",
         "Bu kıssa, kişinin içinde bulunduğu ortam ne kadar bozuk olursa olsun, imanını koruyabileceğini ve çevrenin kötülüğünün onu mazur kılmadığını gösterir. Âsiye, en zorba kişinin yanında bile imanını yaşayabilmiştir.",
         "Allah'a sığınmak, dua etmek ve hakka sarılmak müminin en büyük gücüdür. Âsiye'nin duası, her çağda zor şartlar altında imanını korumaya çalışanlar için örnek olmuştur.",
     ],
     "dersler": ["İnanç, ortam ne olursa olsun korunabilir.", "Sığınma ve dua müminin gücüdür.", "Dünya ihtişamı yerine cennetteki yurdu istemek.", "Kötülüğe ortak olmamak, kişiyi mazur kılmayan bir sorumluluktur."]},
    {"id": "karye", "tur": "sure", "emoji": "🏘️", "ad": "Karye Halkı ve Üç Elçi", "kaynak": "Yâsîn, 13-32",
     "ozet": [
         "Yâsîn sûresinde, Mekke halkına bir uyarı ve ibret olsun diye bir şehrin (karye) halkının hikâyesi anlatılır. Kur'an şehrin adını vermez; bazı tefsirlerde Antakya olduğu söylenir, ancak bu kesin bir bilgi değildir.",
         "Mealen, Allah o şehre önce iki elçi gönderdi. Şehir halkı bu ikisini yalanlayınca üçüncü bir elçi ile destek verildi. Elçiler, “Biz size gönderilmiş elçileriz” dediler. Halk ise, “Siz de bizim gibi bir insansınız; Rahmân hiçbir şey indirmemiştir, siz yalan söylüyorsunuz” diye karşılık verdi.",
         "Elçiler, “Rabbimiz bizim size gönderildiğimizi bilir; bize düşen yalnızca apaçık bir tebliğdir” dediler. Kavim ise onlara, “Sizi uğursuz saydık; vazgeçmezseniz sizi taşlarız ve size elem verici bir azap dokunur” diyerek tehdit etti. Elçiler, uğursuzluğun kendi tutumlarından kaynaklandığını, öğüt verildiği için mi böyle davrandıklarını sordu ve onların haddi aşan bir topluluk olduğunu söyledi.",
         "Tam bu sırada şehrin en uzak köşesinden bir adam koşarak geldi. Kavmine, “Ey kavmim, bu elçilere uyun! Sizden hiçbir ücret istemeyen ve doğru yolda olan kimselere uyun” dedi. Sonra, “Beni yaratana kulluk etmemin nesi var? Hepiniz ona döndürüleceksiniz” diyerek imanını açıkça ilan etti. Kur'an bu adamın adını vermez; rivayetlerde ona Habîb en-Neccâr denir, fakat bu isim hadis ve siyer kaynaklarında kesinlik taşımaz.",
         "Adamın bu cesur sözlerinin ardından kavmi ona zarar verdi; rivayetlere göre onu öldürdüler. Allah ona, “Cennete gir” buyurdu. O ise cennette bile kavmini düşünerek, “Keşke kavmim, Rabbimin beni bağışladığını ve ikram edilenlerden kıldığını bilseydi” dedi.",
         "Allah sonra o kavmin üzerine gökten bir ordu indirmeye ihtiyaç duymadı; mealen, sadece tek bir çığlık oldu ve hepsi sönüp gitti. Kur'an, kullara yazık olduğunu, kendilerine her elçi geldiğinde onunla alay ettiklerini hatırlatır. Kıssa, geçmiş milletlerin helâk olduğunu ve herkesin Allah'ın huzurunda toplanacağını bildirerek biter.",
     ],
     "dersler": ["Hak sözü söylemek cesaret ister; doğru bildiğini açıkça ifade etmelidir.", "Hakkı dinlemeyen, elçilerle alay eden toplum kaybeder.", "Gerçek öğüt veren kişi karşılığında bir şey beklemez.", "Mü'min, kötülük gören biri olsa bile kavminin hidayetini ister."]},
    {"id": "miraç", "tur": "sure", "emoji": "🌌", "ad": "Mi'râc Yolculuğu", "kaynak": "İsrâ, 1; Necm, 1-18",
     "ozet": [
         "İsrâ ve Mi'râc, Peygamberimiz (s.a.v.) için büyük bir teselli ve ikram olarak bir gecede gerçekleşen mucizevî yolculuktur. Bu olay, Peygamberimiz'in amcası Ebû Tâlib ve eşi Hz. Hatice'yi kaybettiği, Tâif'te taşlandığı çetin yılların ardından, hicretten önce yaşanmıştır.",
         "İsrâ sûresinin ilk âyeti mealen şöyledir: Kulunu bir gece Mescid-i Harâm'dan, çevresini mübarek kıldığımız Mescid-i Aksâ'ya götüren Allah noksan sıfatlardan uzaktır; ona âyetlerimizden göstermek için. Hadislerde anlatıldığına göre Peygamberimiz Hz. Cebrâil ile Burak adlı bineğe binerek Kudüs'e gitti, orada peygamberlerle namaz kıldı (imam olduğu rivayet edilir).",
         "Ardından göklere yükseltildi. Sahih hadislerde, çeşitli semâlarda Hz. Âdem, Hz. Îsâ ile Hz. Yahyâ, Hz. Yûsuf, Hz. İdrîs, Hz. Hârûn, Hz. Mûsâ ve yedinci semâda Hz. İbrâhim ile karşılaştığı bildirilir. Necm sûresinde ise onun Sidretü'l-müntehâ'nın yanında Cebrâil'i asıl suretinde gördüğü anlatılır; mealen, “Gözü şaşmadı, haddi aşmadı.”",
         "Bu yolculuğun en önemli sonucu namazın farz kılınmasıdır. Hadislere göre önce günde elli vakit namaz emredildi. Dönüşte Hz. Mûsâ, ümmetinin buna gücü yetmeyeceğini söyleyerek Peygamberimiz'e Allah'tan hafifletme istemesini tavsiye etti. Peygamberimiz defalarca döndü; sayı beşe indirildi. Allah, bu beş vaktin sevabını elli vakit olarak verdi.",
         "Sabah olunca Peygamberimiz olanı Mekkelilere anlattı. Müşrikler alay etti, bazı zayıf imanlılar sarsıldı. Hz. Ebû Bekir ise, “O söylediyse doğrudur” diyerek tasdik etti ve “Sıddîk” lakabını aldı. Müşrikler Mescid-i Aksâ'yı tarif etmesini istediler; Peygamberimiz ayrıntılı biçimde anlattı.",
         "Mi'râc, Peygamberimiz'e verilen kıymetin ve namazın yüceliğinin göstergesidir. Mü'min her namazda Rabbine yönelir; bu nedenle “Namaz mü'minin miracıdır” sözü yaygın olarak söylenir.",
     ],
     "dersler": ["Namaz mü'minin miracıdır; en büyük hediyedir ve özenle kılınmalıdır.", "Allah'ın gücü akılla sınırlandırılamaz; gaybî haberlere iman edilir.", "Zorluktan sonra ikram vardır; sıkıntılı günlerin ardından Allah teselli eder.", "Hz. Ebû Bekir gibi doğru olana teslimiyet göstermek güven kazandırır."]},
    {"id": "kabe", "tur": "sure", "emoji": "🕋", "ad": "Kâbe'nin İnşası", "kaynak": "Bakara, 125-129; Hac, 26-27",
     "ozet": [
         "Kâbe, yeryüzünde Allah'a ibadet için kurulan ilk mescitlerdendir (Âl-i İmrân, 96). Bakara sûresi bu evin İbrâhim ve İsmâil (a.s.) tarafından yükseltilişini anlatır. Rivayetlere göre Hz. Âdem'den beri bir ibadet yeri olduğu söylenir; ancak Kur'an'daki açık bilgi, İbrâhim'in onun temellerini yükselttiğidir.",
         "Mealen, Allah Kâbe'yi insanlar için toplanma yeri ve güvenli bir yer kıldı. İbrâhim'in makamını da namaz kılınacak bir yer edinmelerini istedi. İbrâhim ve İsmâil'e, “Evimi, tavaf edenler, orada kalanlar, rükû ve secde edenler için temiz tutun” diye emretti.",
         "İbrâhim, eşi Hacer ve oğlu İsmâil'i Allah'ın emriyle Mekke'nin kurak vadisine bırakmıştı. Allah'ın ikramıyla Zemzem çıkmış, bölgeye zamanla insanlar yerleşmişti. İsmâil büyüyünce İbrâhim yeniden geldi ve baba oğul Kâbe'nin temellerini birlikte yükseltmeye başladı.",
         "Duvarlar yükselirken, mealen şöyle dua ediyorlardı: “Rabbimiz, bizden kabul buyur. Şüphesiz sen işitirsin, bilirsin. Rabbimiz, bizi sana teslim olmuş kıl; soyumuzdan da sana teslim olmuş bir ümmet çıkar; bize ibadet usullerimizi göster, tövbemizi kabul et.” Ayrıca soylarından, onlara âyetlerini okuyacak, Kitap'ı ve hikmeti öğretecek bir elçi göndermesini istediler. Bu dua, İslâm âlimlerince Peygamberimiz (s.a.v.)'in gelişiyle gerçekleşen dua olarak anlaşılır.",
         "Hac sûresinde ise Allah, İbrâhim'e Kâbe'nin yerini hazırladığını, ona hiçbir şeyi ortak koşmamasını ve insanlar arasında hac çağrısı yapmasını bildirir. Mealen, bu çağrıya yaya olarak ve zayıf develerle uzak yollardan insanlar gelecektir.",
         "Bugün yeryüzünün dört bir yanından milyonlarca insanın Kâbe'ye yönelmesi, bu çağrının sürmekte olduğunu gösterir. Mü'minler günde beş vakit namazı Kâbe'ye dönerek kılarlar.",
     ],
     "dersler": ["İyi amel ihlâsla yapılır ve kabul için dua edilir.", "Aile birlikte hayra koşar; baba oğul birlikte ibadet işine omuz vermiştir.", "Allah'ın evini temiz tutmak, ibadet edenlere hizmet etmek büyük bir görevdir.", "Güzel işi yapan kimse, sonraki nesillerin hidayetini de dilemelidir."]},
    {"id": "zulkifl", "tur": "sure", "emoji": "🌱", "ad": "Hz. Zülkifl ve Hz. İlyâs", "kaynak": "Enbiyâ, 85-86; Sâd, 48; Sâffât, 123-132",
     "ozet": [
         "Kur'an'da iki ayrı peygamberin kısa kısa zikredildiği bu kıssada, onların asıl özellikleri sabır ve salih amel olarak öne çıkar. Bu iki isim hakkında Kur'an'daki bilgiler sınırlıdır; fazla ayrıntı hâlinde bildiklerimiz ise tefsir ve rivayetlere dayanır.",
         "Hz. Zülkifl, Enbiyâ sûresinde Hz. İsmâil ve Hz. İdrîs ile birlikte anılır: “İsmâil'i, İdrîs'i ve Zülkifl'i de an; hepsi sabredenlerdendi. Onları rahmetimize kattık; çünkü onlar salih kimselerdi.” Sâd sûresinde de “seçkinlerden” sayılır. Kur'an, ne kavmini ne de hayatını anlatır.",
         "Bazı müfessirler Zülkifl'in, kendisine verilen bir sorumluluğu (hüküm vermek, oruç tutmak ve ibadete devam etmek gibi) yerine getirme sözü verdiğini ve bunda sabırla devam ettiğini rivayet eder. Adının anlamı olan “kifl sahibi”, yani üstlendiği sorumluluğu eksiksiz yapan kişi olduğunu söyleyenler de vardır. Bu rivayetler kesin değildir; dolayısıyla bu bilgileri “rivayete göre” diye anmak gerekir. Bazı âlimler onu Kur'an'da geçen Hezekiel olabileceği yönünde yorumlamıştır, ama bu da kesin değildir.",
         "Hz. İlyâs ise Sâffât sûresinde biraz daha ayrıntılı anlatılır. Mealen, o da elçilerdendi. Kavmine, “Allah'tan korkmaz mısınız? Yaratıcıların en güzelini bırakıp Ba'l'a mı yalvarıyorsunuz? Allah sizin de babalarınızın da Rabbidir” dedi.",
         "Kavmi onu yalanladı; Kur'an, onların azaba götürüleceğini bildirir. Ancak İlyâs ve Allah'ın ihlâslı kulları bundan istisna edildi. Allah onu övdü ve sonraki nesiller arasında güzel bir ün bıraktı: “İlyâs'a selâm olsun.” Kur'an, “Biz iyilik edenleri böyle ödüllendiririz; o bizim mü'min kullarımızdandı” der.",
         "Bu iki peygamber, tevhid mücadelesinde sabrın ve ihlâsın örnekleridir.",
     ],
     "dersler": ["Sabır ve salih amel peygamberlerin ortak vasfıdır.", "Hakkı anlatırken yılmamak, halk yalanlasa bile görevi sürdürmek gerekir.", "Üstlenilen sorumluluk eksiksiz yerine getirilmelidir.", "Allah güzel davranan kullarının adını hayırla yâd ettirir."]},
    {"id": "hatice", "tur": "dini", "emoji": "💛", "ad": "Hz. Hatice ve İlk Destek", "kaynak": "Buhârî, Bed'ü'l-vahy 3; siyer",
     "ozet": [
         "Hz. Hatice, Mekke'nin saygın ve iffetli bir hanımıydı; ticaretteki başarısı ve ahlâkıyla tanınırdı. Peygamberimiz (s.a.v.)'in dürüstlüğünü ve güvenilirliğini duyarak ona ticaret işini emanet etmiş, ardından onunla evlenmişti. Peygamberimiz o zaman yirmi beş yaşındaydı.",
         "Peygamberimiz kırk yaşına yaklaşırken Hira Mağarası'na çekilmeye ve orada ibadet etmeye başladı. Bir gün Cebrâil gelip ona “Oku!” dedi. Bu ilk vahyin ardından Peygamberimiz, Buhârî'nin rivayetine göre, titreyen yüreğiyle eve döndü ve Hz. Hatice'ye “Beni örtün, beni örtün” dedi. Üstü örtüldü, korkusu geçince olanı anlattı ve “Kendimden korktum” dedi.",
         "Hz. Hatice'nin cevabı, hadis kaynaklarında şöyle aktarılır: “Hayır, vallahi Allah seni asla utandırmaz. Sen akrabalık bağlarını gözetir, yük taşıyanın yükünü paylaşır, yoksulu kazandırır, misafiri ağırlar ve hak yolunda gelen musibetlerde yardım edersin.” Bu sözler, Peygamberimiz'in vahiyden önceki ahlâkının da en güzel tanığıdır.",
         "Sonra Hz. Hatice onu amcasının oğlu Varaka b. Nevfel'e götürdü. Varaka, eski kitapları bilen yaşlı bir Hıristiyan'dı. Olanları dinleyince, “Bu, Mûsâ'ya inen Nâmûs'tur (Cebrâil). Keşke kavmin seni çıkaracakları gün genç olsaydım” dedi. Peygamberimiz, “Onlar beni çıkaracak mı?” diye sorunca, “Evet, senin getirdiğin gibi bir şey getiren herkese düşmanlık edilmiştir” cevabını verdi.",
         "Hz. Hatice, kadınlar ve erkekler arasında Peygamberimiz'e ilk iman eden kişi olarak bilinir. Servetini İslâm davetine adadı; Mekkelilerin boykotu sırasında Şi'b-i Ebî Tâlib'de de Peygamberimiz'in yanında sabretti. Peygamberimiz, onun vefatından sonra uzun yıllar onu hayırla anar, dostlarına ikramda bulunurdu. Vefat ettiği yıla “hüzün yılı” denir.",
     ],
     "dersler": ["Zor zamanda güven ve moral vermek büyük iyiliktir.", "Eş, en yakın destektir; iyi bir yoldaş davaya güç katar.", "Güzel ahlâk, kişinin en iyi referansıdır.", "Malı ve imkânı hak yolunda harcamak kıymetlidir."]},
    {"id": "ebubekir", "tur": "dini", "emoji": "🤍", "ad": "Hz. Ebû Bekir'in Sadâkati", "kaynak": "Buhârî; siyer",
     "ozet": [
         "Hz. Ebû Bekir, Peygamberimiz (s.a.v.)'in çocukluktan beri arkadaşıydı. Erkekler arasında ilk iman edenlerden biri olarak bilinir. Mekke'de güvenilir, cömert ve ahlâkıyla sevilen bir tüccardı. İslâm'ı kabul ettikten sonra kendi malıyla, işkence gören köleleri satın alıp azat etti; Bilâl-i Habeşî onlardan biridir.",
         "Mi'râc olayını sabah Peygamberimiz Mekkelilere anlatınca, müşrikler heyecanla Hz. Ebû Bekir'e koştular: “Arkadaşın bir gecede Kudüs'e gidip geldiğini söylüyor, buna inanır mısın?” Hz. Ebû Bekir, “O mu söyledi?” diye sordu. Evet denince, “Öyle söylediyse doğru söylemiştir” dedi. Bu teslimiyet nedeniyle ona “es-Sıddîk” (çok doğru ve tasdik eden) lakabı verildi.",
         "Hicret yolculuğunda Peygamberimiz'in yoldaşı da o oldu. İkisi Sevr Mağarası'nda üç gün saklandı. Müşrikler mağaranın ağzına kadar geldiğinde Hz. Ebû Bekir endişelendi. Peygamberimiz ona, mealen, “Üzülme, Allah bizimle beraberdir” dedi (Tevbe, 40). Bu olay Kur'an'da “mağaradaki iki kişiden ikincisi” diye anılır.",
         "Hicretin dokuzuncu yılında Tebük seferi için yardım istenince sahabîler malından getirdi. Hz. Ömer, bu defa Ebû Bekir'i geçeceğini düşünerek malının yarısını getirdi. Hz. Ebû Bekir ise bütün malını getirdi. Peygamberimiz, “Ailene ne bıraktın?” diye sorunca, “Onlara Allah'ı ve Resûlünü bıraktım” cevabını verdi. Hz. Ömer, “Ona hiçbir konuda yetişemem” demek zorunda kaldı (Tirmizî, Ebû Dâvûd).",
         "Peygamberimiz vefat ettiğinde herkes şaşkına dönmüşken sakin kalan ve ümmeti toparlayan da Hz. Ebû Bekir oldu. “Muhammed'e tapan varsa bilsin ki Muhammed ölmüştür; Allah'a tapan varsa bilsin ki Allah diridir ve ölmez” dedi. Ardından ilk halife seçildi.",
     ],
     "dersler": ["Doğruluk ve teslimiyet güven kazandırır.", "İnfak, ihlâsla yapılınca değerlidir; gerçek zenginlik Allah'a güvenmektir.", "Zor anlarda dost ve yoldaş olmak büyük erdemdir.", "Kriz zamanlarında sakin kalmak ve ümmeti toparlamak liderlik gerektirir."]},
    {"id": "omer", "tur": "dini", "emoji": "📜", "ad": "Hz. Ömer'in Müslüman Olması", "kaynak": "Siyer (İbn İshak, İbn Sa'd)",
     "ozet": [
         "Ömer b. Hattâb, Mekke'de gücüyle ve kararlılığıyla tanınan bir kimseydi. Müslüman olmadan önce İslâm'a sert düşmanlık eder, Müslümanlara baskı yapardı. Siyer kaynaklarına göre bir gün Peygamberimiz (s.a.v.)'e karşı çıkma niyetiyle kılıcını kuşanıp yola çıktı.",
         "Yolda Nuaym b. Abdullah ona, “Önce kendi evini düzelt; kız kardeşin Fâtıma ve eniştesi Saîd Müslüman oldu” dedi. Ömer öfkeyle kız kardeşinin evine gitti. İçeride Habbâb b. Eret onlara Kur'an öğretiyordu. Ömer'in geldiğini duyunca saklandılar. Ömer içeri girip sesi duyduğunu söyledi, sonra eniştesine vurdu; kız kardeşi araya girince onu da yaraladı.",
         "Kız kardeşi kan içinde kalmasına rağmen, “Evet, Müslüman olduk; yapacağını yap” dedi. Bu cesaret Ömer'i etkiledi, pişman oldu. Okuduklarını görmek istedi. Kız kardeşi, abdest almadan Kur'an sayfalarına dokunamayacağını söyledi; Ömer yıkandı ve Tâhâ sûresinin ilk âyetlerini okudu. Rivayete göre, “Ne güzel ve ne yüce bir söz!” dedi.",
         "Ardından Habbâb'ın saklandığı yerden çıkıp müjdeyi verdi: Peygamberimiz'in “Allah'ım, İslâm'ı Ebû Cehil veya Ömer'den biriyle güçlendir” duasının Ömer hakkında kabul olduğunu söyledi. Ömer, Erkam'ın evine gidip Peygamberimiz'in huzurunda kelime-i şehâdet getirdi. Orada bulunan sahabîler tekbir getirdiler.",
         "Ömer'in Müslüman olmasından sonra Müslümanlar gizlenmeyi bıraktı; Kâbe'de açıktan namaz kıldılar. İbn Mes'ûd, “Ömer müslüman olunca İslâm'ın izzeti arttı” diye anlatmıştır. Peygamberimiz ona “Fârûk” (hakkı bâtıldan ayıran) lakabını verdi. Ömer sonradan ikinci halife oldu ve adaletiyle tanındı.",
     ],
     "dersler": ["Kalp bir anda çevrilebilir; kimseden ümit kesilmemelidir.", "Kur'an'ı dinlemek ve anlamak hidayet vesilesidir.", "Cesaret ve doğruluk, kişiyi etkiler.", "Dua, tarihi değiştirebilen bir güçtür."]},
    {"id": "habesistan", "tur": "dini", "emoji": "⛵", "ad": "Habeşistan'a Hicret", "kaynak": "Siyer; Ahmed b. Hanbel",
     "ozet": [
         "Mekke'de müşriklerin baskısı arttıkça Peygamberimiz (s.a.v.), sahabîlerine, “Habeşistan'a gidin; orada kimseye zulmedilmeyen bir kral vardır” buyurdu. Nübüvvetin beşinci yılında ilk grup, ardından daha büyük bir kafile hicret etti. Bu, İslâm'ın ilk hicretidir.",
         "Mekkeli müşrikler, sahabîleri geri getirmek için Amr b. Âs ve Abdullah b. Ebî Rebîa'yı değerli hediyelerle Habeşistan Kralı Necâşî'ye gönderdi. Önce Necâşî'nin papazlarına hediye verip destek istediler; sonra krala gidip, “Bunlar atalarının dinini bırakıp yeni bir din çıkardılar” diye şikâyet ettiler.",
         "Necâşî, Müslümanları dinlemeden karar vermek istemedi. Müslümanlar adına Cafer b. Ebî Tâlib konuştu: “Biz cahiliyet içindeydik; put taparak, leş yiyerek, kötülük yaparak yaşıyorduk. Allah bize içimizden, doğruluğunu ve güvenilirliğini bildiğimiz bir peygamber gönderdi.” Ahmed b. Hanbel'in rivayetinde Ümmü Seleme bu olayı anlatır.",
         "Necâşî, Kur'an'dan bir şey okumasını isteyince Cafer, Meryem sûresinin başından okudu. Necâşî o kadar ağladı ki sakalı ıslandı; çevresindeki papazlar da gözyaşlarıyla Kur'an'ı dinledi. Necâşî, “Bu da Îsâ'nın getirdiği de aynı kandilden çıkıyor” dedi ve elçileri geri çevirdi. Müşrikler ertesi gün Hz. Îsâ hakkındaki görüşlerini bahane etmek istediyse de Cafer, Kur'an'ın Hz. Îsâ'yı “Allah'ın kulu, elçisi, Meryem'e bırakılan kelimesi” diye tanımladığını söyledi. Necâşî de bunu onayladı.",
         "Müslümanlar Habeşistan'da güven içinde, ibadetlerini yaparak yaşadılar. Necâşî daha sonra Müslüman oldu; vefat ettiğinde Peygamberimiz Medine'de gıyâbî cenaze namazı kıldırdı (Buhârî, Müslim). Habeşistan'a hicret, dinini yaşamak için vatanından ayrılmanın ve doğruyu hikmetle anlatmanın örneğidir.",
     ],
     "dersler": ["Dinini yaşamak için gerekirse hicret etmek.", "Doğru anlatmak ve hakkı güzel biçimde savunmak.", "Adil bir yönetici zulme izin vermez.", "Kur'an'ın etkisi, yüreği olanları ağlatır."]},
    {"id": "sumeyye", "tur": "dini", "emoji": "🌸", "ad": "Sümeyye ve Yâsir Ailesi", "kaynak": "Siyer; İbn Sa'd",
     "ozet": [
         "Mekke'de İslâm'ı ilk kabul edenlerin birçoğu köle ya da himayesiz kimselerdi. Bunlar, müşriklerin en ağır işkencelerine uğradı. Yâsir b. Âmir, eşi Sümeyye bint Hayyât ve oğulları Ammâr ile Abdullah bu ailenin ilk Müslümanlarındandı. Ammâr'ın ilk yedi Müslümandan biri olduğu rivayet edilir.",
         "Siyer kaynaklarına göre bu aile, Mekke'nin kızgın kumlarında, öğle sıcağında demir zırhlar giydirilerek ve çeşitli işkencelerle imanlarından dönmeleri için zorlandı. Ebû Cehil, Mahzûmoğulları'na ait olan bu ailenin başındaki en sert kişiydi.",
         "Peygamberimiz (s.a.v.), onların yanından geçtiğinde işkence gördüklerini görürdü. Mevcut rivayetlere göre, “Ey Yâsir ailesi, sabredin! Size vaat edilen yer cennettir” buyurdu. Bu söz, hem teselli hem de güçlü bir müjdeydi. Ailenin bu işkenceye karşı direnişi, Müslümanlara büyük bir örnek oldu.",
         "Siyer kaynaklarına göre Sümeyye Hanım, Ebû Cehil'in sözüne uymayıp imanından dönmeyince onun tarafından mızrakla şehit edildi. Böylece İslâm'ın ilk şehidi oldu. Yâsir de işkence sonucunda vefat etti. Ammâr ise sonunda işkencenin dayanılmaz hâle gelmesi üzerine dilinde müşriklerin istediklerini söyledi, ancak kalbi imanla doluydu.",
         "Ammâr bu durumdan çok üzülüp Peygamberimiz'e gelince, Peygamberimiz ona kalbinin nasıl olduğunu sordu. Ammâr “İmanla dolu” deyince, “Yine zorlanırsan aynısını yapabilirsin” buyurdu. Nahl sûresinin 106. âyeti, kalbi imanla dolu olduğu hâlde zorla küfür sözü söyleyenin sorumlu olmadığını bildirir. Âlimler bu âyetin Ammâr hakkında indiğini rivayet etmiştir. Ammâr, sonradan Sıffîn Savaşı'nda şehit düştü.",
     ],
     "dersler": ["İman uğruna sabretmek en büyük şereftir.", "Zulme boyun eğmemek, hakkı korumak mü'minin görevidir.", "Zor altında kalan kimseye Allah kolaylık tanımıştır.", "Şehitlerin ve sabredenlerin mükâfatı cennettir."]},
    {"id": "musab", "tur": "dini", "emoji": "🎒", "ad": "Mus'ab b. Umeyr", "kaynak": "Siyer; Buhârî",
     "ozet": [
         "Mus'ab b. Umeyr, Mekke'nin en yakışıklı, en zengin ve şık gençlerinden biriydi. Annesi onu çok şımartır, en güzel kokuları ve giysileri ona alırdı. Rivayete göre Mekke'de onun giydiği ayakkabıyı giyen bile az olurdu.",
         "Mus'ab, Erkam'ın evinde Peygamberimiz (s.a.v.)'in tebliğini duyarak Müslüman oldu. Ailesinden gizledi, ancak sonunda öğrenildi. Annesi ve ailesi onu hapsetti, zorladı; o ise imanından vazgeçmedi. Servetini ve rahatını bırakıp Habeşistan'a hicret eden Müslümanlardan oldu.",
         "Akabe biatlarından sonra Peygamberimiz, Medineli Müslümanlara Kur'an öğretmesi ve İslâm'ı anlatması için Mus'ab'ı Medine'ye gönderdi. Kaynaklarda ona “Mukri” (okutan) denir. Esʻad b. Zürâre'nin evinde kalarak Medinelilere Kur'an okudu, namaz kıldırdı. Güzel ahlâkı ve nazik üslubuyla Saʻd b. Muâz ve Useyd b. Hudayr gibi önderlerin Müslüman olmasına vesile oldu.",
         "Bir yıl içinde Medine'de neredeyse her evde İslâm'dan söz edilir hâle geldi. Sonraki yıl Medine'den hac için gelen yetmiş üç kişilik heyetle Akabe'de Peygamberimiz'e biat edildi; bu, hicretin kapısını açtı.",
         "Mus'ab, Uhud Savaşı'nda sancaktarlık yaptı. Savaş sırasında sancağı korurken şehit düştü. Hadis kaynaklarında Habbâb b. Eret'ten, Mus'ab'ın şehit olduğunda kefenlenecek bir bezden başka mal bırakmadığı anlatılır. Bir hırka ile örtülünce ayakları açıkta kaldı; başını örtünce ayakları açılıyordu. Peygamberimiz, başının örtülmesini, ayaklarının üzerine ise izhir otu konulmasını emretti (Buhârî).",
     ],
     "dersler": ["Dünya rahatı imandan üstün değildir.", "Güzel ahlâk ve tebliğ çok kişiyi etkiler.", "Zenginlikten vazgeçmek, hakka bağlanmanın göstergesidir.", "Emaneti ve görevi sonuna kadar korumak gerekir."]},
    {"id": "kabehakem", "tur": "dini", "emoji": "🪨", "ad": "Hacerülesved ve Hakemlik", "kaynak": "Siyer (İbn İshak)",
     "ozet": [
         "Peygamberimiz (s.a.v.) henüz peygamber olmadan, otuz beş yaşlarındayken Mekkeliler Kâbe'yi yeniden inşa etmeye karar verdiler. Eski yapı sel baskınlarından ve yangından zarar görmüştü. Kuraysh kabileleri iş bölümü yaparak duvarları kaldırdı; yapım sırasında Peygamberimiz de taş taşıdı.",
         "Duvarlar Hacerülesved'in yerleştirileceği yüksekliğe gelince büyük bir anlaşmazlık çıktı. Her kabile, taşı yerine koyma şerefini kendisinin kazanması gerektiğini düşünüyordu. Aralarında tartışma öyle büyüdü ki, bazıları silaha sarılmaya, hatta kana bulanmış kaplara ellerini sokarak ölüm yemini etmeye başladı. Siyer kaynakları bu gerginliğin dört beş gün sürdüğünü anlatır.",
         "Kuraysh'in en yaşlılarından Ebû Ümeyye b. Muğîre bir çözüm önerdi: Mescidin kapısından ilk girecek kişi aralarında hakem olsun. Herkes bu teklifi kabul etti. İlk giren kişi Muhammed (s.a.v.) oldu. Onu görünce, “Bu Emîn'dir, ona razıyız; bu Muhammed'dir” dediler.",
         "Peygamberimiz sorunu dinleyip bir örtü getirtti. Hacerülesved'i eliyle örtünün ortasına koydu. Sonra her kabilenin ileri gelenlerine örtünün bir ucundan tutmalarını, taşı birlikte kaldırmalarını söyledi. Taş yerine gelince onu kendi eliyle alıp yerine yerleştirdi. Böylece herkes bu şerefe ortak oldu.",
         "Bu olay, Peygamberimiz'in peygamberlik gelmeden önce de hikmetli, adil ve güvenilir biri olarak tanındığını gösterir. Mekkelilerin ona “el-Emîn” demesi bu sebeptendir. Kâbe'nin inşası sırasında maddi imkân yetmediği için Hatîm kısmı dışarıda bırakıldı. Kâbe'nin bugünkü hâlinde Hatîm kısmı onun bir bölümü olarak yer alır.",
     ],
     "dersler": ["Adalet ve hikmet kavgayı önler.", "Güvenilir olmak itibar kazandırır.", "Ortak paydada buluşmak, herkesi onurlandıran çözüm üretir.", "Anlaşmazlıkta sakinlik ve akıl yol gösterir."]},
    {"id": "bedevi", "tur": "dini", "emoji": "🕌", "ad": "Mescitte Bevleden Bedevi", "kaynak": "Buhârî, Müslim",
     "ozet": [
         "Medine'de Mescid-i Nebevî, Müslümanların hem ibadet hem de toplanma yeriydi. Bir gün Peygamberimiz (s.a.v.) sahabîleriyle birlikte mescitte otururken şehir dışından gelen bir bedevi içeri girdi ve mescidin bir köşesinde bevletmeye başladı. Bu kişi İslâm'ı yeni öğrenmişti ve mescidin hürmetini bilmiyordu.",
         "Sahabîler bunu görünce hemen tepki gösterdiler, “Dur, dur!” diyerek ona müdahale etmeye kalktılar. Bazı rivayetlerde adama doğru yürüdükleri anlatılır. Peygamberimiz ise onları durdurdu: “Bırakın onu, sözünü kesmeyin” buyurdu (Buhârî, Müslim).",
         "Adam işini bitirince Peygamberimiz bir kova su getirtip bevlin üzerine dökülmesini emretti. Ardından adamı yanına çağırdı ve ona yumuşak bir dille, “Bu mescitler bevl ve pislik için değildir; Allah'ı anmak, namaz kılmak ve Kur'an okumak içindir” diye açıkladı. Başka bir rivayette Peygamberimiz sahabîlere, “Siz kolaylaştırıcı olarak gönderildiniz, zorlaştırıcı olarak gönderilmediniz” buyurmuştur.",
         "Bedevi bu davranıştan çok etkilendi. Ebû Hureyre'nin rivayetinde, adam namaz sonrasında şöyle dua etti: “Allah'ım, beni ve Muhammed'i bağışla; bizimle birlikte başka kimseyi bağışlama.” Peygamberimiz tebessüm ederek, “Allah'ın geniş olan rahmetini daralttın” dedi.",
         "Bu olay, pek çok âlim tarafından, cahillere hoşgörüyle yaklaşma ve gerekli bilgiyi güzel ahlâkla verme konusunda en çarpıcı örneklerden sayılır. Eğer sahabîler adamı sert biçimde durdurup kaçırsalardı, belki hem bevl mescidin başka yerlerine yayılacak, hem de adam İslâm'dan soğuyacaktı. Peygamberimiz hem mescidin temizliğini sağladı hem de bir gönlü kazandı.",
     ],
     "dersler": ["Cahile yumuşak davranmak, ona doğruyu öğretmenin en etkili yoludur.", "Gerçek güzellik yumuşaklıktadır; sertlik uzaklaştırır.", "Küçük zarar ile büyük zararı önlemek için sabır gerekir.", "İnsanlara kolaylaştırmak, zorlaştırmamak esastır."]},
    {"id": "zeyd", "tur": "dini", "emoji": "🏠", "ad": "Zeyd b. Hârise", "kaynak": "Siyer; Buhârî",
     "ozet": [
         "Zeyd b. Hârise, Kelb kabilesinden bir çocuktu. Annesiyle birlikte dayılarına giderken kabile saldırısında esir alındı ve Mekke'de bir pazarda köle olarak satıldı. Hz. Hatice'nin yeğeni Hakîm b. Hızâm onu satın alıp halasına hediye etti, Hz. Hatice de onu Peygamberimiz (s.a.v.)'e bağışladı. Peygamberimiz onu azat etmeden önce de ona çok iyi davrandı.",
         "Zeyd'in ailesi uzun süre onu aradı. Babası Hârise ve amcası, Mekke'ye geldiklerinde onun Peygamberimiz'in yanında olduğunu öğrendiler. Peygamberimiz'e gidip, “Fidyesini ne isterseniz verelim, bize teslim et” dediler. Peygamberimiz, “Zeyd'e sorun; sizinle gitmek isterse fidyesiz alın” buyurdu.",
         "Zeyd'e sorulunca o, “Ben Resûlullah'ı hiç kimseye tercih etmem; o bana hem baba hem amca yerindedir” dedi. Babası şaşırdı, “Köleliği özgürlüğe, baban ve amcana tercih mi ediyorsun?” dedi. Zeyd, “Bu adamda öyle bir şey gördüm ki ondan ayrılamam” cevabını verdi.",
         "Bunun üzerine Peygamberimiz onu Kâbe'ye götürüp herkesin önünde azat etti ve evlât edindiğini ilân etti. Mekkelilere “Zeyd b. Muhammed” diye çağrılırdı. Sonradan Ahzâb sûresi evlatlığın gerçek evlat sayılmayacağını bildirince, “Onları babalarının adıyla çağırın” emri geldi ve ona yine Zeyd b. Hârise denildi. Kur'an'da adı geçen tek sahabî odur (Ahzâb, 37). Bu âyet, Peygamberimiz'in Zeyd ile Zeyneb'in evliliği konusunu anlatır.",
         "Zeyd, Peygamberimiz'in en sevdiği kişilerdendi; sahabîler ona “Resûlullah'ın sevgilisi” derdi. Hz. Hatice'den sonra erkekler içinde ilk Müslüman olanlardandır. Hicretin sekizinci yılında Mûte Savaşı'nda ordunun ilk komutanıydı ve orada şehit düştü. Oğlu Usâme de sonradan komutanlık yaptı.",
     ],
     "dersler": ["Sevgi ve güven bağı kandan güçlüdür.", "Adalet ve merhamet insanı özgürleştirir.", "Hakkı bulan kimse, dünya rahatlığına tercih eder.", "İyi davranış, esaretteki kalbi bile kazanır."]},
    {"id": "suheyb", "tur": "dini", "emoji": "💎", "ad": "Süheyb-i Rûmî ve Malı", "kaynak": "Siyer; Hâkim",
     "ozet": [
         "Süheyb b. Sinân, küçükken Bizans topraklarında esir düşüp Mekke'ye getirilmiş, orada yıllarca yaşamış bir sahabîdir. Rumlar arasında büyüdüğü için “Rûmî” diye anılır. Mekke'de ticaret yaparak epey mal biriktirdi. İslâm'ın ilk dönemlerinde iman edenlerden olup işkence gördü.",
         "Peygamberimiz (s.a.v.) Medine'ye hicret ettikten sonra Süheyb de hicret etmek istedi. Ancak Mekkeliler izin vermedi. Siyer kaynaklarında şöyle anlatılır: “Sen bize geldiğinde bir şeyin yoktu, burada malını kazandın; malınla birlikte gidemezsin.” Süheyb, “Malımı bırakırsam beni serbest bırakır mısınız?” diye sordu. Onlar da bunu kabul etti. Süheyb bütün malını onlara bıraktı ve Medine'ye yöneldi.",
         "Hakîm ve diğer kaynaklarda anlatıldığına göre, Süheyb Kuba'ya ulaştığında Peygamberimiz onu uzaktan görüp, “Alışveriş kârlı oldu, Ebû Yahyâ! Alışveriş kârlı oldu!” diye üç kez buyurdu. Süheyb, “Ya Resûlallah, bunu sana Cebrâil söylemiş olmalı” dedi. Peygamberimiz buna Bakara sûresi 207. âyetin indiğini haber verdi.",
         "Âyet mealen şöyledir: “İnsanlar arasında öyleleri vardır ki, Allah'ın rızasını kazanmak için kendini feda eder. Allah da kullarına çok şefkatlidir.” Bazı müfessirler bu âyetin Süheyb hakkında indiğini, bazıları ise hicret gecesi Hz. Ali'nin Peygamberimiz'in yatağında yatmasıyla ilgili olduğunu rivayet etmiştir. Dolayısıyla bu konuda farklı rivayetler vardır; âyet genel olarak Allah rızası için canını ve malını feda eden herkesi kapsar.",
         "Süheyb, Medine'de de cömertliğiyle tanındı; mal biriktirmedi, yoksullara yedirmeye devam etti. Peygamberimiz ona hayır dua etmişti. Hz. Ömer yaralandığında, vefatından sonra namazı kıldırma görevini ona vermiştir; bu da ona duyulan güveni gösterir. Hicretin 38. yılında vefat etti.",
     ],
     "dersler": ["Dinin için mal feda edilir; fedâkârlık kaybettirmez.", "Hak karşılığı kaybolmaz, Allah daha hayırlısını verir.", "Dünya malı, bir gün bırakılacak bir emanettir.", "Allah rızası için yapılan fedâkârlık ödüllendirilir."]},
    {"id": "bedir", "tur": "dini", "emoji": "⚔️", "ad": "Bedir Savaşı", "kaynak": "Enfâl, 5-19; Âl-i İmrân, 123-126; siyer",
     "ozet": [
         "Bedir Savaşı, hicretin ikinci yılında Ramazan ayında yapılan ve Müslümanların ilk büyük savaşıdır. Mekkeli müşrikler, Medine'ye göç eden Müslümanların mallarına el koymuşlardı. Ebû Süfyân'ın idaresindeki Kureyş kervanı Şam'dan dönerken Peygamberimiz (s.a.v.) bu kervanı takip etmek için çıktı. Ebû Süfyân yön değiştirip kervanı kurtardı; fakat Mekke'den Ebû Cehil önderliğinde bin kişilik bir ordu çıkmıştı.",
         "Müslümanların sayısı yaklaşık 313 idi; yanlarında çok az at ve deve vardı. Peygamberimiz, sahabîlerle istişare etti. Muhâcirler ve Ensâr, destek olacaklarını bildirdiler. Sa'd b. Muâz, “Ya Resûlallah, denize atlasan bile seninle atlarız” dedi. Enfâl sûresi bu durumu, Müslümanların bir kısmının hoşlanmadığı hâlde mü'minlerin yola çıkarıldığını ifade eder.",
         "Savaştan önceki gece Peygamberimiz çadırında sabaha kadar dua etti. Hadis kaynaklarına göre, “Allah'ım, bu küçük topluluk helâk olursa yeryüzünde sana ibadet eden kalmaz” diyerek yakardı. Hz. Ebû Bekir omzuna örtüsünü koyup, “Yeter ya Resûlallah, Allah vaadini yerine getirecek” dedi. Allah, bin melekle yardım edeceğini bildirdi (Enfâl, 9). Ayrıca yağmur yağdırarak Müslümanları rahatlattı, uyku bastırdı.",
         "Cuma günü (17 Ramazan) savaş başladı. Müslümanlar kısa sürede zafer kazandı. Müşriklerden Ebû Cehil gibi büyükleri dâhil yetmiş kadar kişi öldü, yetmiş kadarı esir alındı. Müslümanlardan ise on dört kişi şehit oldu.",
         "Esirler konusunda Peygamberimiz sahabîlerle istişare etti. Esirlerin birçoğundan fidye alınmasına karar verildi. Okuma yazma bilen ama fidye ödeyemeyenlerin, Medineli çocuklardan on kişiye okuma yazma öğretmesi karşılığında serbest bırakılabileceği siyer kaynaklarında yer alır. Peygamberimiz sahabîlere esirlere iyi davranmayı tavsiye etti. Birçok esir bu iyiliği sonradan hatırlamıştır.",
         "Bedir'e katılanlara “Bedir ehli” denir ve hadislerde onlar için büyük fazilet bildirilir.",
     ],
     "dersler": ["Sayıdan çok iman ve tevekkül önemlidir.", "Esire bile adaletle davranmak İslâm ahlâkındandır.", "Dua ile birlikte çalışmak ve istişare etmek gerekir.", "Allah'ın yardımı, sabır ve ihlâsla gelir."]},
    {"id": "uhud", "tur": "dini", "emoji": "🏔️", "ad": "Uhud Savaşı", "kaynak": "Âl-i İmrân, 121-175; siyer",
     "ozet": [
         "Bedir'deki yenilginin acısını çıkarmak isteyen Mekkeliler, hicretin üçüncü yılında yaklaşık üç bin kişilik bir orduyla Medine'ye yöneldi. Müslümanlar yaklaşık yedi yüz kişiyle Uhud Dağı'nın eteğinde karşılık verdi. Savaştan önce Peygamberimiz (s.a.v.) elli okçuyu Aynayn Tepesi'ne yerleştirdi ve onlara, “Biz kazansak da kaybetsek de sizi çağırmadıkça yerinizden ayrılmayın” diye tembihledi (Buhârî).",
         "Savaşın başında Müslümanlar üstünlük sağladı, müşrikler dağıldı. Bunu gören okçuların çoğu “zafer kazanıldı, ganimet toplayalım” diyerek tepeden indi. Komutanları Abdullah b. Cübeyr ve birkaç arkadaşı emri hatırlatıp yerlerinde kalsa da, Hâlid b. Velîd'in süvarileri boşalan tepeden Müslümanların arkasına dolandı. Müslümanlar kuşatma altında kaldı.",
         "Bu baskın sonucunda yetmiş kadar Müslüman şehit oldu. Bunların arasında Peygamberimiz'in amcası Hz. Hamza ve sancaktar Mus'ab b. Umeyr de vardı. Peygamberimiz yüzünden yaralandı, dişi kırıldı, miğferi başına batmıştı. Bir ara “Muhammed öldürüldü” diye haber yayıldı ve bazı Müslümanlar moralini yitirdi. Ancak Ka'b b. Mâlik onun hayatta olduğunu fark edip seslendi.",
         "Peygamberimiz'i koruyan sahabîler, özellikle Talha b. Ubeydullah, Ebû Dücâne ve Sa'd b. Ebî Vakkâs, büyük fedakârlık gösterdi. Hz. Ebû Bekir, Hz. Ömer, Hz. Ali ve diğerleri de onun yanında yer aldı. Ebû Süfyân dağın altından seslenip karşılık aldı; müşrikler Mekke'ye döndü. Müslümanlar yaralıları topladı, şehitleri defnetti.",
         "Âl-i İmrân sûresi bu olaya uzun uzun değinir. Mealen, “Gevşemeyin, üzülmeyin; eğer mü'minseniz üstün olan sizsiniz.” Bu âyetler, yenilgi sırasında teselli ve öğüt verir; “Peygamber ancak bir elçidir, ondan önce de elçiler gelip geçti” diyerek Peygamberimiz'in vefatı hâlinde de dinin sürmesi gerektiğini bildirir. Ertesi gün Peygamberimiz yaralı sahabîlerle düşmanı Hamrâülesed'e kadar takip etti.",
     ],
     "dersler": ["Komutanın emri titizlikle uygulanmalı.", "Yenilgiden ibret alınır, ümit kesilmez.", "Dünyaya tamah etmek, başarıyı kaybettirebilir.", "Zor anda Allah'a güvenmek ve birlikte kalmak gerekir."]},
    {"id": "hendek", "tur": "dini", "emoji": "🛡️", "ad": "Hendek Savaşı", "kaynak": "Ahzâb, 9-25; siyer",
     "ozet": [
         "Hicretin beşinci yılında Mekkeliler, Medine'den sürülen Yahudi Nadîroğulları'nın kışkırtmasıyla birçok Arap kabilesiyle ittifak kurdu. “Ahzâb” (birleşik gruplar) denen bu ordu, on bin kişi civarındaydı. Medine'yi savunan Müslümanların sayısı ise yaklaşık üç bindi.",
         "Peygamberimiz (s.a.v.) sahabîlerle istişare etti. Fars asıllı Selmân-ı Fârisî, “Bizim ülkemizde düşman gelince etrafa hendek kazılır” diyerek bir plan önerdi. Medine'nin üç tarafı evler ve hurmalıklarla korunduğu için açık olan kuzey tarafına hendek kazıldı. Bu, Araplar arasında o zamana kadar pek bilinmeyen bir savunma yöntemiydi.",
         "Hendek kazma işi, soğuk ve açlık içinde yapıldı. Sahabîler karınlarına taş bağlayarak çalıştı; Peygamberimiz de onlarla birlikte toprak taşıdı. Buhârî'de anlatıldığına göre, hendek kazılırken sert bir kayaya rastlandı. Peygamberimiz kazmayı vurunca kayadan kıvılcımlar çıktı ve o her vuruşta Müslümanlara ilerideki fetihleri müjdeledi.",
         "Düşman ordusu gelip hendeği görünce şaşırdı; geçemediler, kuşatmayı sürdürdüler. Bir süre ok atışmaları oldu. Bazı müşrik süvariler dar bir geçitten atlayıp geçti, ancak Hz. Ali ile karşılaşarak bozguna uğradı. Bu sırada Medine'deki Kurayzaoğulları'nın antlaşmayı bozduğu haberi, Müslümanların endişesini arttırdı.",
         "Ahzâb sûresi bu sıkıntıyı şöyle anlatır: gözler dönmüş, yürekler gırtlağa gelmişti; mü'minler çetin bir imtihana tabi tutuldu. Nu'aym b. Mes'ûd, gizlice Müslüman olup düşman safları arasında kuşku yaydı. Sonunda Allah, mealen, düşman üzerine şiddetli bir rüzgâr ve görmediğiniz ordular (melekler) gönderdi. Çadırlar devrildi, ateşler söndü, düşman çekilmek zorunda kaldı.",
         "Peygamberimiz, ardından, “Bundan sonra biz onlara savaş açacağız, onlar bize açamayacaklar” buyurdu (Buhârî).",
     ],
     "dersler": ["Akılcı plan ve istişare önemlidir.", "Zorlukta sabır ve dua en büyük sığınaktır.", "Başkalarının faydalı fikrinden yararlanmak akıllılıktır.", "Lider, zahmeti halkıyla birlikte paylaşır."]},
    {"id": "hudeybiye", "tur": "dini", "emoji": "🖋️", "ad": "Hudeybiye Antlaşması", "kaynak": "Fetih, 1-29; Buhârî",
     "ozet": [
         "Hicretin altıncı yılında Peygamberimiz (s.a.v.) rüyasında Müslümanların Mescid-i Harâm'a güvenle girdiğini gördü. Bunun üzerine yaklaşık bin dört yüz sahabîyle umre için Mekke'ye yola çıktı. Savaş niyetleri yoktu; yanlarında kurbanlık develer vardı ve ihrama girmişlerdi.",
         "Mekkeliler bu durumu duyunca Müslümanların şehre girmesine izin vermemeye karar verdi. Peygamberimiz, çatışmadan kaçınarak Mekke yakınındaki Hudeybiye'de konakladı. Müşriklerle elçiler gidip geldi. Hz. Osman Mekke'ye elçi gönderildi; onun öldürüldüğü haberi yayılınca sahabîler ağaç altında Peygamberimiz'e biat etti. Buna “Bey'at-ı Rıdvân” denir; Fetih sûresi bu biattan razı olduğunu bildirir.",
         "Sonunda Süheyl b. Amr ile antlaşma yapıldı. Maddeler Müslümanlara zor göründü: Müslümanlar o yıl geri dönecek, ertesi yıl gelecekti; Mekke'den Medine'ye kaçan kişi geri verilecek, Medine'den Mekke'ye gidenler iade edilmeyecekti; on yıl savaş olmayacaktı. Antlaşma metninde “Resûlullah” yazılmasına bile Süheyl itiraz etti. Peygamberimiz bunu da kabul edip Hz. Ali'ye kendi eliyle silmesini söyledi; Ali ise silmeye çekindi (Buhârî).",
         "Sahabîler çok üzüldü; Hz. Ömer bile itiraz etti. Antlaşma bittikten sonra Peygamberimiz, “Kalkın, kurbanlarınızı kesin, tıraş olun” buyurdu. Kimse kalkmadı. Hz. Ümmü Seleme'nin tavsiyesiyle Peygamberimiz hiçbir şey söylemeden kurbanını kesti ve tıraş oldu. Bunu görünce sahabîler de aynısını yaptı.",
         "Dönüş yolunda Fetih sûresi indi: mealen, “Şüphesiz biz sana apaçık bir fetih verdik.” Antlaşma sayesinde savaş durdu; insanlar Müslümanlarla serbestçe görüştü ve İslâm'ı daha iyi tanıdı. İki yıl içinde Müslüman olanların sayısı önceki yıllardan fazla oldu. Mekkelilerin antlaşmayı bozması ise Mekke'nin fethine yol açtı.",
     ],
     "dersler": ["Uzun vadeli hayır için kısa vadeli taviz verilebilir.", "Barış, dinin yayılmasına yardım eder.", "Peygamber'e teslimiyet, zorlu anlarda bile hayırlıdır.", "İstişare ve danışmak, doğru çözümü bulmaya yardım eder."]},
    {"id": "fetih", "tur": "dini", "emoji": "🕊️", "ad": "Mekke'nin Fethi", "kaynak": "Nasr sûresi; Fetih; siyer",
     "ozet": [
         "Hudeybiye Antlaşması'ndan iki yıl sonra Mekkeliler, müttefiki olan Hüzâa kabilesine saldırarak antlaşmayı bozdu. Bunun üzerine Peygamberimiz (s.a.v.), hicretin sekizinci yılında Ramazan ayında on bin kişilik bir orduyla Mekke'ye yöneldi. Plan gizli tutuldu; Mekkeliler Müslümanların yaklaştığını ancak Merrüzzahrân'da yakılan binlerce ateşi görünce anladı.",
         "Ebû Süfyân Peygamberimiz'e getirildi ve orada Müslüman oldu. Peygamberimiz ona şeref olsun diye, “Kim Ebû Süfyân'ın evine girerse güvendedir; kim evine kapanırsa güvendedir; kim Mescid-i Harâm'a girerse güvendedir” buyurdu. Böylece şehre kan dökülmeden girilmesi sağlandı. Yine de bir iki küçük çatışmada ölenler oldu.",
         "Peygamberimiz, devesinin üzerinde başı eğik, tevazu ile Mekke'ye girdi. Tevazudan alnı neredeyse devesinin boynuna değiyordu. Sonra Kâbe'yi tavaf etti; etrafındaki putları, “Hak geldi, bâtıl yok oldu; bâtıl zaten yok olmaya mahkûmdur” (İsrâ, 81) âyetini okuyarak yıktı. Kâbe içindeki resimler silindi.",
         "Mekkeliler Kâbe'nin etrafında toplanmış, Peygamberimiz'in kendilerine ne yapacağını bekliyordu. Yıllarca ona eziyet etmiş, onu yurdundan çıkarmışlardı. Peygamberimiz onlara Hz. Yûsuf'un kardeşlerine söylediği sözleri hatırlatarak, “Bugün size kınama yoktur; gidin, hepiniz serbestsiniz” dedi. Bu af, birçok kişinin gönlünü İslâm'a ısındırdı.",
         "Namaz vakti gelince Hz. Bilâl, bir zamanlar Mekke'de işkence gören bir köle iken, Kâbe'nin üzerine çıkarak ezan okudu. Nasr sûresi bu zaferin ardından, mealen, “Allah'ın yardımı ve fetih geldiğinde, insanların akın akın Allah'ın dinine girdiğini gördüğünde Rabbini hamd ile tesbih et ve ondan bağışlanma dile” buyurur. Peygamberimiz bu sûreden sonra tesbih ve istiğfarını artırdı.",
     ],
     "dersler": ["Güç varken affetmek en büyük erdemdir.", "Zafer kibir değil şükür getirir.", "Verilen sözü tutmak ve ahde vefa, toplumların barışıdır.", "Af, kalpleri kazanmanın en güçlü yoludur."]},
    {"id": "kab", "tur": "dini", "emoji": "🌙", "ad": "Kâ'b b. Mâlik'in Tövbesi", "kaynak": "Tevbe, 117-119; Buhârî",
     "ozet": [
         "Kâ'b b. Mâlik, Ensâr'dan, Akabe biatında ve Uhud'da bulunmuş, şiirleriyle de tanınan bir sahabîydi. Hicretin dokuzuncu yılında Peygamberimiz (s.a.v.) Tebük seferine çıkma çağrısı yaptı. Sefer zor bir zamandaydı: yaz sıcağı, hurma hasat vakti, uzun mesafe ve güçlü bir Bizans ordusu söz konusuydu.",
         "Kâ'b'ın anlatımına göre (Buhârî), o savaşlara hiç mazeretsiz geri kalmamıştı ve bu sefer maddi imkânı da vardı. Her sabah “yarın hazırlanırım” diye erteledi; sonunda ordu çoktan yola çıkmıştı. Kendini çok pişman etti; çünkü Medine'de geri kalanlar ya mazeretli ya da münafıktı.",
         "Peygamberimiz Tebük'ten dönünce, mazeretsiz geri kalanlar gelip yeminle bahaneler sundu. Peygamberimiz onların dışlarını kabul etti, içlerini Allah'a bıraktı. Kâ'b ise yalan söylemek yerine, “Hayır, mazeretim yoktu; hiç bu kadar rahat ve zengin olmamıştım” diye doğruyu söyledi. Peygamberimiz, “Allah hakkında karar verene kadar bekle” buyurdu.",
         "Peygamberimiz ve Müslümanlar, Kâ'b ile birlikte Mürâre b. Rebî' ve Hilâl b. Ümeyye ile konuşmayı bıraktı. Elli gün boyunca selâm bile alınmadı. Kâ'b, yer genişliğine rağmen kendisine dar geldiğini, ruhunun daraldığını anlatır. Bu sırada Gassân kralı kendisine mektup yazıp yanına çağırdı; Kâ'b bunu da bir imtihan sayıp mektubu yaktı. Elli gün sonra, sabah namazında, Tevbe sûresi 117-119. âyetlerle tövbelerinin kabul edildiği bildirildi.",
         "Müjdeci seslenince Kâ'b secdeye kapandı. Peygamberimiz yüzü ışıldayarak ona, “Annenin seni doğurduğu günden beri geçen en hayırlı gününle müjdelen” buyurdu. Kâ'b, mallarını Allah yoluna adamak istedi; Peygamberimiz bir kısmını tutmasını söyledi. Kâ'b, “Allah beni doğruluğumla kurtardı; hayatım boyunca yalnız doğruyu söyleyeceğim” dedi. Tevbe sûresinin sonunda “Doğrularla beraber olun” buyurulur.",
     ],
     "dersler": ["Doğruluk kurtarır; yalan geçici rahatlık, gerçek yük verir.", "Tövbe kabul edilir, sabır sonuç verir.", "Hata yapıldığında bahane aramak yerine hatayı kabul etmek gerekir.", "Sınav anında Allah'a bağlılık ve sabır gerekir."]},
    {"id": "suffe", "tur": "dini", "emoji": "🕌", "ad": "Suffe Ashâbı", "kaynak": "Siyer; Ebû Nuaym",
     "ozet": [
         "Peygamberimiz (s.a.v.) Medine’ye hicret edip Mescid-i Nebevî’yi inşa ettiğinde, Mekke’den her şeyini bırakarak gelen bazı Müslümanların kalacak evi, ailesi ve geçimi yoktu. Bunların bir kısmı mescidin gölgelik bir bölümüne, “suffe” denilen sundurmaya yerleşti. Bu yüzden onlara “Ashâb-ı Suffe”, yani Suffe ehli denildi.",
         "Suffe ehlinin sayısı zamanla değişmiştir. Ebû Hureyre’nin anlattığına göre onlardan yetmiş kadarını görmüştü. Bu sahabîler gündüzleri Peygamberimiz’in yanında Kur’an ve hadis öğrenir, geceleri mescitte kalırlardı. Bir kısmı odun toplayıp ya da su taşıyıp harçlık çıkarırdı; fakat çoğu zaman ellerinde yiyecek bir şey bulunmazdı.",
         "Peygamberimiz onların halini sürekli gözetirdi. Sahih rivayetlerde, kendisine sadaka gelirse tamamını Suffe ehline gönderdiği, hediye gelirse hem onlara yolladığı hem de kendisi için bir pay ayırdığı bildirilir. Bakara sûresinde de Allah yolunda kendini adamış, yeryüzünde dolaşıp kazanç sağlayamayan, haya ettikleri için kimseden bir şey istemeyen yoksullara yardım edilmesi mealen övülerek emredilir; Suffe ehlinin bu ayetin kapsamına girdiği bilgisi tefsirlerde yer alır.",
         "Ebû Hureyre bu topluluğun en meşhur üyesidir. Açlıktan kıvrandığı günler olduğunu, karnına taş bağladığını anlatır. Buhârî’de geçen bir olayda Peygamberimiz ona bir kâse süt gösterir, Suffe ehlini çağırmasını ister ve süt hepsine yeter. Önce kendisi pay bekler gibi içinden geçirse de, Peygamberimiz ona “Al, iç” buyurana kadar ikram edip herkesi doyurur.",
         "Suffe, bir bakıma ilk İslâm okulu gibiydi. Buradan çıkan sahabîler hem Kur’an’ı hem Peygamberimiz’in sözlerini ezberleyip sonradan başka şehirlere öğretmen ve elçi olarak gittiler. Ebû Hureyre’nin en çok hadis rivayet eden sahabî olması da bu yakın sohbet ortamına bağlanır. Bu bilgiler Ebû Nuaym’ın Hilyetü’l-Evliyâ’sı gibi eserlerde de anlatılır.",
         "Suffe ehlinin hikâyesi iki yönlü bir ibret taşır: Bir yanda ilim için dünyalıktan vazgeçen gönüllü yoksullar, öbür yanda onları yalnız bırakmayan bir toplum ve önder.",
     ],
     "dersler": ["İlim için sabır, fedakârlık ve gayret gerekir.", "Yoksulu ve ilim talebesini gözetmek toplumun ortak görevidir.", "Elindekini paylaşmak, az olsa da bereket getirir.", "Yoksulluk, kişinin değerini düşürmez; asıl kıymet ilim ve takvâdadır."]},
    {"id": "mektum", "tur": "dini", "emoji": "🌟", "ad": "Abdullah b. Ümmü Mektûm", "kaynak": "Abese, 1-12; Tirmizî",
     "ozet": [
         "Abdullah b. Ümmü Mektûm, Peygamberimiz’in hanımı Hz. Hatice’nin akrabasıdır; doğuştan gözleri görmüyordu. İslâm’ın ilk yıllarında Müslüman oldu ve ilim öğrenmeye çok istekliydi. Mekke’de Müslümanların zor günler geçirdiği bir dönemde yaşadığı bir olay, Abese sûresinin inmesine vesile oldu.",
         "Tirmizî ve diğer kaynaklardaki rivayete göre Peygamberimiz (s.a.v.), Kureyş’in ileri gelenlerinden bazılarıyla görüşüyor, onların İslâm’a gelmesini çok arzu ediyordu; çünkü onlar iman ederse halkın da yöneleceğini umuyordu. Tam o sırada Abdullah çıkageldi ve “Ey Allah’ın Resûlü, Allah’ın sana öğrettiğinden bana da öğret” diye ısrar etti. Gözleri görmediği için kimlerle konuşulduğunu fark etmemişti.",
         "Peygamberimiz bu araya girmeden biraz hoşlanmadı, yüzünü çevirip o ileri gelenlerle konuşmaya devam etti. Bunun üzerine Abese sûresi indi. Ayetler mealen şöyle der: “Yanına âmâ geldi diye yüzünü ekşitti ve arkasını döndü. Ne bilirsin, belki o arınacaktı; ya da öğüt alacak, öğüt ona fayda verecekti.” Allah, kendini yeterli sayıp ilgisiz davrananla uğraşmak yerine, kalbi saygıyla gelen kimsenin önemsenmesi gerektiğini bildirdi.",
         "Peygamberimiz bu uyarıyı büyük bir ciddiyetle karşıladı. Siyer kaynaklarında, Abdullah’ı gördüğünde “Rabbimin beni hakkında uyardığı kişiye merhaba” diyerek onu güler yüzle karşıladığı ve ona ihtiyacını sorduğu anlatılır. Bu da Peygamberimiz’in vahye ne kadar bağlı ve alçak gönüllü olduğunu gösterir.",
         "Abdullah Medine’ye hicret etti. Hz. Bilâl ile birlikte Mescid-i Nebevî’nin müezzinliğini yaptı. Buhârî ve Müslim’deki bir hadise göre Peygamberimiz, “Bilâl geceleyin ezan okur; siz İbn Ümmü Mektûm ezan okuyana kadar yiyip için” buyurmuştur. Rivayetlere göre Peygamberimiz Medine’den seferlere çıkarken birkaç kez onu şehirde yerine vekil bıraktı. Kaynaklarda Kâdisiyye’ye katıldığı da anlatılır.",
         "Bu olay, Kur’an’ın peygamberine bile hatasız bir ahlâk talep ettiğini ve engelli kardeşlerimize saygı göstermemiz gerektiğini öğretir.",
     ],
     "dersler": ["Kimseyi görünüşü, makamı ya da engeli yüzünden küçümsememek.", "Öğrenmek isteyen kimseye önce ilgi göstermek.", "Allah’ın uyarısını kabul etmek, büyüklüğü azaltmaz, artırır.", "Engelli bir sahabî de toplumun önemli görevlerini üstlenebilir."]},
    {"id": "veda", "tur": "dini", "emoji": "🌄", "ad": "Veda Hutbesi", "kaynak": "Müslim; siyer",
     "ozet": [
         "Hicretin onuncu yılında Peygamberimiz (s.a.v.) hac için Mekke’ye gitti. Bu, hayatındaki tek hac olduğu için “Veda Haccı” diye anılır. Kendisiyle birlikte çok büyük bir Müslüman kalabalığı hacca katıldı; rivayetlerde bu sayı yüz bin ve daha fazla olarak geçer. Dokuz Zilhicce günü Arafat’taki Urene vadisinde, devesinin üzerinde Veda Hutbesi’ni okudu.",
         "Kalabalığın hepsi sesi duyamadığı için Rabîa b. Umeyye gibi bazı sahabîler hutbenin cümlelerini yüksek sesle tekrar ediyordu. Hutbeyi Müslim’deki Câbir hadisi ve başka rivayetler nakleder. Peygamberimiz önce can ve mal dokunulmazlığını açıkladı: “Bu gününüz, bu ayınız, bu şehriniz nasıl haramsa, kanlarınız ve mallarınız da birbirinize öyle haramdır.”",
         "Sonra Cahiliye döneminin kan davalarının kaldırıldığını bildirdi, ilk olarak kendi akrabalarından birinin davasını bıraktığını söyledi. Faizin de ortadan kalktığını açıkladı ve işe amcası Abbas’ın faiz alacağından başladı. Kadınlar hakkında “Allah’tan korkun; onlar Allah’ın emaneti olarak sizin yanınızdadır” buyurdu ve onlara iyi davranmayı tavsiye etti.",
         "Hutbenin en önemli kısımlarından biri insanların eşitliğidir. Ahmed b. Hanbel’deki rivayette şöyle geçer: “Ey insanlar, Rabbiniz birdir, babanız birdir. Arap’ın Arap olmayana, Arap olmayanın Arap’a, beyazın siyaha, siyahın beyaza üstünlüğü yoktur; üstünlük ancak takvâ iledir.”",
         "Peygamberimiz, ümmetine iki şeyi emanet bıraktığını söyledi: Allah’ın Kitabı’na sarılanlar yolunu şaşırmazdı. Hutbenin sonunda “Ben tebliğ ettim mi?” diye sordu; kalabalık “Evet” deyince göğe parmağını kaldırıp “Allah’ım, şahit ol” dedi ve “Burada bulunanlar bulunmayanlara ulaştırsın” buyurdu.",
         "Aynı günlerde Mâide sûresinin “Bugün sizin için dininizi tamamladım” mealindeki ayeti indi. Peygamberimiz bu hacdan yaklaşık iki ay sonra, Rebîülevvel ayında vefat etti. Veda Hutbesi bu yüzden İslâm’ın insan hakları, adalet ve kardeşlik anlayışının özeti sayılır.",
     ],
     "dersler": ["İnsanlar eşittir; üstünlük ancak takvâdadır.", "Can, mal ve ırz dokunulmazdır.", "Kadınlara iyi davranmak emanete sahip çıkmaktır.", "Kur’an ve Sünnet’e sarılan yolunu şaşırmaz.", "Hak bilgi, bilenden bilmeyene ulaştırılmalıdır."]},
    {"id": "veysel", "tur": "dini", "emoji": "🌿", "ad": "Veysel Karânî", "kaynak": "Müslim; Ebû Nuaym",
     "ozet": [
         "Veysel Karânî, yani Üveys b. Âmir el-Karenî, Yemen’de yaşayan bir tâbiîdir. Peygamberimiz (s.a.v.) zamanında Müslüman olmuş, ona gönülden bağlanmış ama annesine hizmet ettiği için Medine’ye gidip onu görememişti. Bu yüzden sahabî sayılmaz; sahabeden sonraki nesil olan tâbiînin en meşhurlarındandır.",
         "Müslim’de Hz. Ömer’den gelen rivayete göre Peygamberimiz şöyle buyurdu: “Tâbiînin en hayırlısı Üveys adında bir adamdır. Annesi vardır. Vücudunda alaca bir hastalık vardı; Allah’a dua etti, bir dirhem büyüklüğündeki yer dışında hastalığı geçti. Onu kim görürse, sizin için bağışlanma dilemesini istesin.” Peygamberimiz bu sözleri Hz. Ömer’e ve Hz. Ali’ye söylemiştir.",
         "Hz. Ömer halife olduğunda Yemen’den gelen birliklere her seferinde “Aranızda Üveys b. Âmir var mı?” diye sorardı. Sonunda onu buldu. Üveys’e hastalığını ve annesini sordu; bunların Peygamberimiz’in tarif ettiği gibi olduğunu görünce, Peygamberimiz’in tavsiyesini aktardı ve kendisi için bağışlanma dilemesini istedi. Üveys bunu yaptı.",
         "Hz. Ömer ondan nereye gitmek istediğini sorunca Üveys Kûfe’yi söyledi. Hz. Ömer, orada valiye yazıp ona yardım etmek istedi. Üveys ise insanlar arasında bilinmeyen bir yoksul olarak kalmayı tercih etti. Rivayetlere göre bir sonraki yıl Yemenli bir şahıs onu hacda gördüğünü ve yoksul bir kişi olduğunu anlattı; ardından Üveys Kûfe’ye yerleşti.",
         "Ebû Nuaym gibi siyer ve tabakat müellifleri onun zühd ve gizlilik hâlini uzun uzun anlatır. Sıffîn Savaşı’nda Hz. Ali’nin safında şehit düştüğü rivayet edilir. Halk arasında hakkında anlatılan kimi menkıbeler ise sağlam kaynaklara dayanmaz; sahih olan, yukarıdaki hadistir.",
         "Veysel Karânî’nin hikâyesi gösterişten uzak, anneye hizmeti her şeyden önde tutan ve Allah katında yüksek makama ulaşan bir kulun örneğidir.",
     ],
     "dersler": ["Anneye hizmet, büyük bir ibadettir; onun rızası uğruna fedakârlık edilir.", "Mü’minin değeri şöhretle değil, samimiyetle ölçülür.", "Peygamberi görmeden de ona gönülden bağlanmak mümkündür.", "Gizli iyilik, insanları yüceltir."]},
    {"id": "osman", "tur": "dini", "emoji": "💧", "ad": "Hz. Osman ve Rûme Kuyusu", "kaynak": "Buhârî; Tirmizî",
     "ozet": [
         "Peygamberimiz (s.a.v.) ve Muhacirler Medine’ye geldiklerinde şehrin içme suyu sıkıntısı vardı. Tatlı su veren Rûme Kuyusu bir Yahudi’ye aitti ve sahibi suyu para karşılığı satıyordu. Müslümanlar için bu hem güç bir masraf hem de ciddi bir ihtiyaç hâline gelmişti.",
         "Tirmizî ve Nesâî’nin rivayet ettiği hadiste Peygamberimiz şöyle buyurdu: “Kim Rûme Kuyusu’nu satın alıp Müslümanların kullanımına verirse, Allah ona cennette ondan daha hayırlısını verir.” Bu sözü duyan Hz. Osman harekete geçti ve kuyuyu satın almak istedi.",
         "Kaynakların anlattığına göre sahibi önce kuyuyu satmaya yanaşmadı. Hz. Osman o zaman kuyunun yarısını, rivayete göre on iki bin dirheme satın aldı ve gün paylaşımı yaptı: Bir gün kuyu onun, bir gün Yahudi’nin olacaktı. Hz. Osman’ın günlerinde Müslümanlar iki günlük suyu çekip topladı; Yahudi’nin günü ise kimse su almaya gelmedi. Bunun üzerine adam diğer yarıyı da sattı. Rakamlar rivayetten rivayete değişir.",
         "Hz. Osman kuyuyu hem Müslümanlar hem de ihtiyacı olan herkes için vakfetti. Bu, İslâm tarihinin ilk önemli su vakıflarından biri sayılır. Kuyunun suyundan herkes serbestçe yararlandı. Hz. Osman’ın cömertliği yalnızca bununla sınırlı değildi: Tebûk Seferi’nde orduyu donatmak için büyük bir yardım yaptığı da rivayet edilir; Peygamberimiz “Bundan sonra Osman’ın yaptığı hiçbir şey ona zarar vermez” buyurmuştur.",
         "Bu hikâye, sadaka-i câriye denilen sürekli iyiliğin güzel bir örneğidir. Sahibi vefat etse de insanlar yararlandığı sürece sevabı devam eder. Hadiste de “İnsan ölünce ameli kesilir; ancak sadaka-i câriye, faydalanılan ilim ve kendisine dua eden hayırlı evlat bunun dışındadır” buyurulmuştur.",
         "Rûme Kuyusu’nun hikâyesi, ihtiyaç duyulan yerde mal ve imkânla toplumun hizmetine koşmanın cennetle müjdelenen bir davranış olduğunu gösterir.",
     ],
     "dersler": ["Vakıf ve sadaka-i câriye ölümden sonra da sevap kazandırır.", "Toplumun ihtiyacına cömertçe ve zamanında koşmak gerekir.", "Su gibi ortak ihtiyaçlar kimsenin ticaret konusu yapılmamalıdır.", "Peygamberimiz’in teşvikine hemen uymak imanın göstergesidir."]},
    {"id": "selman", "tur": "dini", "emoji": "🔍", "ad": "Selman-ı Fârisî'nin Arayışı", "kaynak": "Ahmed b. Hanbel; siyer",
     "ozet": [
         "Selman, İran’ın İsfahan yöresinde, ateşe tapan (Mecûsî) bir ailede büyüdü. Babası köyün ileri gelenlerindendi. Bir gün Hıristiyanların ibadetini görünce, kendi dininden daha doğru bir yol olduğunu düşündü ve hakikati aramak için yola çıktı. Bu yolculuğu Ahmed b. Hanbel’in Müsned’inde kendi ağzından uzun bir rivayetle anlatılır.",
         "Önce Şam’da bir piskoposun yanında kaldı. Piskopos halkın bağışlarını kendisine saklayan biri çıkınca, ondan ayrıldı. Sonra Musul, Nusaybin ve Amûriye’deki dürüst rahiplere hizmet etti. Her biri ölürken ona bir sonraki kişiyi tavsiye etti. Amûriye’deki son rahip, yakında bir peygamberin çıkacağını söyledi: Hurmalık bir beldeye hicret edecek, hediyeyi kabul edip sadakayı yemeyecek, iki omzu arasında peygamberlik mührü olacaktı.",
         "Selman, bu peygamberi aramak üzere bir kervana katıldı; fakat yolda kendisini aldattılar ve köle olarak sattılar. Önce bir Yahudi’nin yanında, sonra Medine’de Beni Kurayza’dan birinin yanında çalıştı. Hurmalıkları gördüğünde aradığı yere geldiğini düşündü.",
         "Peygamberimiz (s.a.v.) Medine’ye geldiğinde Selman onu birkaç kez sınadı. Önce sadaka olarak yiyecek getirdi; Peygamberimiz kendisi yemedi, sahabîlere verdi. Sonra hediye getirdi; Peygamberimiz hem yedi hem de paylaştı. Ardından omzundaki mührü gördü ve Müslüman oldu. Böylece rahibin anlattığı üç işaret gerçekleşmişti.",
         "Selman efendisiyle mükâtebe yaptı: Üç yüz hurma fidanı dikip yetiştirecek ve belli bir miktar altın ödeyecekti. Peygamberimiz sahabîlerden yardım topladı, fidanları kendi eliyle dikti ve Selman hürriyetine kavuştu. Hendek Savaşı’nda şehrin etrafına hendek kazılmasını Selman önerdi; bu, Fars savaş tekniğinden bilinen bir yöntemdi. Peygamberimiz hakkında rivayet edilen “Selman bizdendir, ehl-i beyttendir” sözü de onun değerini gösterir.",
         "Bu hikâye, sabırla hakikati arayanın bulacağını, Allah’ın dinini kabul eden herkesin kardeş olduğunu gösterir.",
     ],
     "dersler": ["Hakikati aramak sabır, emek ve fedakârlık ister.", "İslâm bütün milletleri kucaklar; üstünlük ırkla değil imanla ölçülür.", "Doğru bilgiyi bulmak için tecrübeli ve dürüst kişilere yönelmek gerekir.", "Zorluklar, hakikate ulaşmayı engellemez."]},
    {"id": "ismail", "tur": "sure", "emoji": "🐑", "ad": "Hz. İsmâil ve Kurban Olayı", "kaynak": "Sâffât, 99-111",
     "ozet": [
         "Hz. İbrâhim, kavmi tarafından ateşe atılmak istenince Allah onu kurtardı. Memleketini bırakıp hicret ederken Rabbine şöyle dua etti: “Rabbim, bana salihlerden bir evlat ver.” Sâffât sûresi 100-101. ayetlerde Allah, ona yumuşak huylu bir oğul müjdelediğini bildirir. Bu oğul, Müslümanların çoğunluğunca Hz. İsmâil olarak kabul edilir; ayette isim geçmez, bazı âlimler Hz. İshak’tan söz edildiğini de söylemiştir.",
         "Çocuk büyüyüp babasıyla birlikte koşuşturacak çağa gelince İbrâhim ona şöyle dedi: “Yavrucuğum, rüyamda seni kurban ettiğimi görüyorum; bir düşün, ne dersin?” Peygamberlerin rüyaları vahiy sayılır. İsmâil hiç tereddüt etmeden cevap verdi: “Babacığım, sana emredileni yap. İnşaallah beni sabredenlerden bulacaksın.”",
         "Bu ayet, baba ile oğlun nasıl bir teslimiyet içinde olduğunu gösterir. İkisi de Allah’ın emrine boyun eğdi. İbrâhim oğlunu yüzüstü yatırdı. Tam o sırada Allah ona seslendi: “Ey İbrâhim! Rüyayı gerçekleştirdin. Biz iyilik edenleri işte böyle ödüllendiririz. Bu gerçekten apaçık bir imtihandı.”",
         "Allah İsmâil’in yerine büyük bir kurbanlık verdi. Kur’an bunu “büyük bir kurbanla fidye ettik” diye anlatır. Hadis ve tefsir kaynaklarında bu kurbanlığın cennetten gelen bir koç olduğu rivayet edilir. Allah, İbrâhim’e selâm gönderdi ve onu sonraki nesiller arasında güzel bir ün sahibi yaptı.",
         "Olayın sonraki dönemlere etkisi büyüktür. Kurban Bayramı’nda hayvan kesmek, bu teslimiyetin hatırasını yaşatır. Hz. İbrâhim ve Hz. İsmâil, Kâbe’yi birlikte yeniden yükseltip Allah’a “Rabbimiz, bizden kabul buyur” diye dua etmişlerdir (Bakara 127). Mekke’de Hz. Hacer ve Zemzem kuyusunun hikâyesi de bu aileye aittir.",
         "Kurban, yalnızca bir hayvanı kesmek değil; Allah’a ve rızasına yaklaşmak, paylaşmak ve nefsin sevdiklerini O’nun emrine feda edebilmektir.",
     ],
     "dersler": ["Allah’a teslimiyet ve emre uymak imanın özüdür.", "Evlât, babasının sözünü Allah’ın emrine uygun olduğu sürece dinlemelidir.", "Allah, samimi teslimiyeti zorlaştırmadan kolaylaştırır.", "Kurban, paylaşmanın ve Allah’a yakınlaşmanın ibadetidir."]},
    {"id": "havariler", "tur": "sure", "emoji": "🤲", "ad": "Hz. Îsâ ve Havârîler", "kaynak": "Âl-i İmrân, 52-55; Saff, 14",
     "ozet": [
         "Hz. Îsâ, İsrâiloğulları’na gönderilen bir peygamberdi. Allah ona mucizeler verdi: Çamurdan kuş şekli yapıp üfleyince Allah’ın izniyle canlanıyor, doğuştan âmâyı ve alacalı hastayı iyileştiriyor, Allah’ın izniyle ölüleri diriltiyordu (Âl-i İmrân 49). Buna rağmen kavminin büyük kısmı ona inanmadı.",
         "Âl-i İmrân sûresi 52. ayet bu duruma işaret eder: Îsâ onların inkârını hissedince, “Allah yolunda bana yardımcı olacak kimdir?” diye sordu. Havârîler, yani onun yakın öğrencileri ve yardımcıları şöyle cevap verdi: “Biz Allah’ın yardımcılarıyız. Allah’a inandık; Müslüman olduğumuza şahit ol.” Kur’an’da havârîlerin sayısı belirtilmez; geleneksel olarak onlara on iki denir.",
         "Havârîler Allah’a dua etti: “Rabbimiz, indirdiğine inandık ve peygambere uyduk; bizi şahitlik edenlerle beraber yaz.” Bu söz, onların bağlılığını ve Allah’tan yardım dileklerini gösterir. Saff sûresi 14. ayette de müminlere “Meryem oğlu Îsâ’nın havârîlere ‘Allah yolunda bana yardımcı olacak kimdir?’ dediği gibi siz de Allah’ın yardımcıları olun” diye seslenilir.",
         "İnkâr edenler Îsâ’ya karşı tuzak kurdu; Allah da onların tuzağını boşa çıkardı. Âl-i İmrân 55’te Allah şöyle buyurur: “Ey Îsâ, seni alacağım, katıma yükselteceğim ve seni inkâr edenlerden arındıracağım; sana uyanları kıyamete kadar inkâr edenlerin üstünde tutacağım.” Nisâ sûresinde de Yahudilerin onu öldürmediği ve asmadığı, ama durumun onlara öyle gösterildiği bildirilir (Nisâ 157-158).",
         "Müslümanlar Îsâ’nın Allah’ın kulu ve peygamberi olduğuna, Meryem’in mucizevî oğlu olduğuna ve Allah’ın onu göğe yükselttiğine inanır. Ayrıca Îsâ’nın, kıyamete yakın bir zamanda tekrar yeryüzüne inip adaletle hükmedeceğini bildiren sahih hadisler vardır.",
         "Bu kıssa, hakikat yolunun tek başına yürünmediğini, samimi yardımcıların iyiliğe omuz verdiğini gösterir. Hz. Îsâ’ya inananlar sayıca az olsa da Allah’ın nazarında çok değerliydi.",
     ],
     "dersler": ["Hakkı destekleyen samimi yardımcılar her zaman bulunur.", "Allah elçilerini ve onlara uyanları korur.", "İman, söze değil teslimiyete ve şahitliğe dayanır.", "Kalabalığın inkârı, hakikatin değerini azaltmaz."]},
    {"id": "alihicret", "tur": "dini", "emoji": "🛏️", "ad": "Hz. Ali'nin Hicret Gecesi", "kaynak": "Siyer (İbn İshak); Ahmed b. Hanbel",
     "ozet": [
         "Mekke’de müşriklerin baskısı artınca Peygamberimiz (s.a.v.) Müslümanlara Medine’ye hicret etmelerini söyledi. Kendisi ise Allah’ın izni gelene kadar Mekke’de kaldı. Sonunda Kureyş ileri gelenleri Dârü’n-Nedve’de toplanıp Peygamberimiz’i ortadan kaldırmaya karar verdiler. Enfâl sûresi 30. ayet bu tuzağı mealen şöyle anlatır: “Hani inkâr edenler seni tutuklamak, öldürmek ya da sürmek için tuzak kuruyorlardı; onlar tuzak kurarken Allah da tuzak kuruyordu. Allah tuzak kuranların en hayırlısıdır.”",
         "Siyer kaynaklarına (İbn İshak) göre, bu işi kabilelerin hepsinden genç savaşçılar yapacaktı ki kan davası tek kabileye kalmasın. Gece Peygamberimiz’in evini kuşattılar ve sabaha kadar beklediler. Cebrâil, Peygamberimiz’e durumu bildirdi ve yatağında yatmamasını söyledi.",
         "Peygamberimiz, amcasının oğlu Hz. Ali’yi yatağına yatırdı; ona bir miktar yeşil bir hırka örttü. Müşriklerin Peygamberimiz’e bıraktığı emanetleri sahiplerine geri vermesini de ona emretti. Mekkeliler düşman olsalar da Peygamberimiz’e güvenir ve kıymetli eşyalarını emanet bırakırlardı. Hz. Ali bu görevi hiç tereddüt etmeden kabul etti; kuşatma altındaki evde yatmak ölüm tehlikesi taşıyordu.",
         "Rivayete göre Peygamberimiz evden çıkarken Yâsîn sûresinin ilk ayetlerini okudu ve müşriklerin başlarına bir avuç toprak serpti; hiçbiri onu görmedi. Ebû Bekir ile birlikte Sevr Mağarası’na gitti. Müşrikler sabah yataktakinin Hz. Ali olduğunu fark edince şaşırıp öfkelendiler; Ali’ye Peygamberimiz’in yerini sordular, o da bilmediğini söyledi. Bir miktar sıkıştırdılar, sonra bıraktılar.",
         "Hz. Ali birkaç gün Mekke’de kalıp emanetleri sahiplerine tek tek teslim etti. Ardından Medine’ye giderek Kuba’da Peygamberimiz’e kavuştu. Bu yolculuk yaya olarak gerçekleşti; rivayete göre ayakları yara olmuştu.",
         "Bu olay, bir Müslümanın canını tehlikeye atsa da emaneti ve sözü korumasının örneğidir. Düşmanın bile emanetine ihanet edilmez, çünkü ahlâk düşmanlık yüzünden değişmez.",
     ],
     "dersler": ["Allah yolunda cesaret ve fedakârlık göstermek gerekir.", "Emanet, düşmana ait olsa bile sahibine teslim edilir.", "Allah’a tevekkül edenin planı, düşmanın planından üstündür.", "Önder ve yardımcı arasındaki güven büyük işleri başarır."]},
    {"id": "hamza", "tur": "dini", "emoji": "🏹", "ad": "Hz. Hamza'nın Müslüman Olması", "kaynak": "Siyer (İbn İshak, İbn Sa'd)",
     "ozet": [
         "Hz. Hamza, Peygamberimiz’in amcası ve aynı zamanda süt kardeşiydi. Yaşça ona yakın, Kureyş’in kuvvetli ve cesur delikanlılarından biri olarak tanınırdı. Peygamberlik başladıktan sonra bir süre Müslüman olmadı; fakat yeğenine karşı yapılan haksızlıkları da hoş görmezdi.",
         "Siyer kaynaklarında (İbn İshak, İbn Sa’d) anlatıldığına göre bir gün Safâ tepesinde Ebû Cehil, Peygamberimiz’e hakaret etti ve ona eziyet etti. Peygamberimiz hiç karşılık vermeden evine döndü. Olayı Abdullah b. Cud’ân’ın cariyesi uzaktan görmüştü.",
         "Hz. Hamza avdan dönüyordu; yayı omzundaydı. Cariye ona yaşananları anlattı. Hz. Hamza çok öfkelendi, Kâbe’ye gidip Ebû Cehil’in başına yayıyla vurdu ve “Sen ona sövüyorsun, ben de onun dinindeyim; gücün yetiyorsa karşılık ver!” dedi. Ebû Cehil’in yanındakiler karşılık vermek istese de o, kendi adamlarını durdurdu.",
         "Hz. Hamza bu sözü öfkeyle söylemişti ve sonrasında bir süre şüphe içinde kaldı. Rivayete göre Kâbe’nin yanında Allah’a dua etti: “Eğer bu din doğruysa kalbime yerleştir.” Allah kalbini imana açtı. Peygamberimiz’e gelip durumu anlattı ve gerçekten Müslüman oldu. Bazı rivayetlere göre bu, peygamberliğin altıncı yılında gerçekleşti.",
         "Hz. Hamza’nın Müslüman olması Mekke’deki Müslümanlar için büyük bir moral ve koruma oldu. Kureyş eziyetlerini bir süre azalttı, çünkü onu ciddiye alıyorlardı. Bedir Savaşı’nda üstün bir savaşçılık gösterdi. Uhud’da şehit düştü; Vahşî’nin mızrağıyla vurulduğu bilinir.",
         "Peygamberimiz onun şehadetine çok üzüldü. Hz. Hamza’ya “Seyyidü’ş-şüheda”, yani şehitlerin efendisi unvanı verilmiştir ve Peygamberimiz ona defalarca cenaze namazı kıldı. Hamza’nın hikâyesi, bir insanın ilk adımı öfkeyle atsa da Allah’ın hidayetiyle samimi bir imana ulaşabileceğini gösterir.",
     ],
     "dersler": ["Haksızlığa karşı durmak ve mazlumun yanında olmak gerekir.", "Başlangıçtaki öfke, samimi arayışla hidayete dönüşebilir.", "Aile bağları ve vefa, yiğitliğin parçasıdır.", "İman edince fedakârlık da başlar."]},
    {"id": "bahira", "tur": "dini", "emoji": "☁️", "ad": "Rahip Bahîrâ ve Küçük Muhammed", "kaynak": "Siyer (İbn İshak); Tirmizî",
     "ozet": [
         "Peygamberimiz (s.a.v.) küçük yaşta, babasını ve annesini kaybetmişti; dedesi Abdülmuttalib’in ardından amcası Ebû Tâlib’in himayesinde büyüdü. Siyer kaynaklarına göre on iki yaşlarındayken Ebû Tâlib’in ticaret kervanıyla Şam’a gitti. Yolculuk sırasında Busra şehrine yaklaşıldığında bir olay yaşandı.",
         "İbn İshak ve Tirmizî’deki rivayete göre Busra’da Bahîrâ adlı bir rahip kilisesinde yaşıyordu. Kervanın yaklaştığını görünce bir bulutun Peygamberimiz’i gölgelediği ve ağaç gölgesinin ona doğru eğildiği anlatılır. Bahîrâ, Kureyşlilere bir ziyafet hazırlayıp onları davet etti. Genç Muhammed (s.a.v.) eşyaların başında kalmıştı; Bahîrâ özellikle ‘bütün kervan geldi mi?’ diye sordu ve onu çağırttı.",
         "Bahîrâ çocuğa baktı, durumunu ve uyku hâlini sordu; omuzlarının arasındaki peygamberlik işaretini gördü. Sonra Ebû Tâlib’e şöyle dedi: “Bu çocuk âlemlerin efendisidir; Allah onu âlemlere rahmet olarak gönderecek.” Rahip ayrıca onun ileride peygamber olacağını, kitaplarında bu işaretlerin yazılı olduğunu bildirdi.",
         "Bahîrâ, Ebû Tâlib’e çocuğu Bizans’taki ve Yahudilerden gelebilecek kötülükten korumasını, onu Şam’a götürmeyip Mekke’ye geri döndürmesini tavsiye etti. Çünkü işaretleri tanıyan kişiler ona zarar vermek isteyebilirdi. Ebû Tâlib de ticaretini kısa tutup yolculuğu tamamladı ve Mekke’ye döndü.",
         "Bu olay hakkında bazı rivayetlerin senet bakımından tartışmalı olduğunu bilmek gerekir. Tirmizî rivayeti “hasen-garîb” saymıştır; fakat birkaç ayrıntısı (örneğin yanında Ebû Bekir ve Bilâl’in bulunması) hadis âlimlerince eleştirilmiştir. Bu yüzden bu hikâyeyi siyer rivayeti olarak kabul etmek daha doğrudur.",
         "Peygamberimiz’in daha çocukken özel bir koruma altında olduğu ve gelecek bir peygamberin müjdesinin önceki ehl-i kitap âlimlerince bilindiği, bu ve benzeri rivayetlerle anlatılır.",
     ],
     "dersler": ["Allah, peygamberini çocukluğundan itibaren korur ve hazırlar.", "Çocuğu korumak ve gözetmek aile büyüklerinin görevidir.", "İlim sahibi insanlar hakikatin işaretlerini fark eder.", "Rivayetleri aktarırken kaynağın sağlamlığına dikkat edilmelidir."]},
    {"id": "halime", "tur": "dini", "emoji": "🍼", "ad": "Halîme ve Süt Annelik", "kaynak": "Siyer (İbn İshak, İbn Sa'd)",
     "ozet": [
         "O dönemde Mekke eşrafı çocuklarını sağlıklı büyüsün diye çöl hayatı yaşayan bedevî kabilelere süt anneye verirdi. Peygamberimiz (s.a.v.) doğmadan önce babası Abdullah vefat etmişti. Doğumundan sonra süt anne arayışı başladı. Fakat yetim bir çocuğun ailesinden yeterli ödeme alınamayacağını düşünen süt anneler onu almak istemedi.",
         "Beni Sa’d kabilesinden bir grup kadın Mekke’ye geldi. Aralarında Halîme bint Ebî Züeyb de vardı. O yıl kıtlık vardı; Halîme’nin zayıf bir eşeği ve süt vermeyen devesi, kendi bebeği için bile yeterince sütü yoktu. Diğer kadınlar çocukları aldı; Halîme ise hiçbir çocuk bulamadı. Kocasına “Boş dönmektense şu yetimi alayım” dedi. Kocası Hâris de buna razı oldu. İbn İshak’taki bu rivayete göre Halîme çocuğu kucağına aldığında göğsünde süt arttı.",
         "Halîme’nin anlattığına göre kuru devenin memelerine süt geldi, hep birlikte doyunca yattılar. Yolda zayıf eşek hızlandı, kervanın önüne geçti. Beni Sa’d diyarına dönünce kuraklık içindeki topraklarında, onların koyunları diğerlerinden daha çok süt verir oldu. Halîme bu bereketi hep anlatırdı.",
         "Peygamberimiz iki yıl Halîme’nin yanında kaldı, sonra Mekke’ye anneye götürüldü. Annesi Âmine ve ailesi, bölgenin sağlıklı havasını ve bir salgın korkusunu gerekçe göstererek çocuğu tekrar Halîme’ye gönderdi. Orada Halîme’nin çocukları, özellikle süt kardeşi Şeymâ, onunla beraber büyüdü.",
         "Müslim’de geçen bir hadise göre Peygamberimiz çocukken oyun oynarken Cebrâil gelip göğsünü yarıp kalbini temizledi; bu olay “şakk-ı sadr” olarak bilinir. Halîme korkup çocuğu Mekke’ye geri getirdi. Peygamberimiz altı yaşında annesini de kaybetti.",
         "Peygamberimiz hayatı boyunca Halîme’ye ve ailesine vefa gösterdi. Hüneyn Savaşı’nda esirler arasında Şeymâ’yı tanıdı, ona çok saygı gösterdi, hediye verdi ve serbest bıraktı. Hikâye, yetime sahip çıkmanın bereket getirdiğini ve emek verenin karşılığını göreceğini anlatır.",
     ],
     "dersler": ["Yetime sahip çıkmak hayır ve bereket getirir.", "Allah’ın seçtiği, ilk bakışta önemsiz görünse de değerli çıkar.", "İyilik yapana vefa borçtur.", "Süt annelik de anneliktir; ona saygı gösterilir."]},
    {"id": "akabe", "tur": "dini", "emoji": "🌙", "ad": "İkinci Akabe Biatı", "kaynak": "Siyer (İbn İshak); Ahmed b. Hanbel",
     "ozet": [
         "Peygamberimiz (s.a.v.), peygamberliğin on üçüncü yılında Mekke’deki baskı yüzünden yeni bir yurt arıyordu. Hac mevsimlerinde kabileleri dolaşıp İslâm’ı anlatıyordu. Medineliler (Evs ve Hazrec) Yahudilerden bir peygamberin geleceğini duymuştu; bu sebeple İslâm’a açık davrandılar. Bir yıl önceki Birinci Akabe Biatı’ndan sonra Mus’ab b. Umeyr Medine’ye gönderilmiş ve orada İslâm yayılmaya başlamıştı.",
         "Ertesi yıl hac mevsiminde Medine’den çok sayıda Müslüman Mekke’ye geldi. Ka’b b. Mâlik’in Ahmed b. Hanbel’de aktardığı rivayete göre, yetmiş üç erkek ve iki kadın (Nesîbe bint Ka’b ve Esmâ bint Amr) Mina’da Akabe denilen yerde, gece yarısından sonra gizlice toplandı. Peygamberimiz’in yanında amcası Abbas vardı; Abbas o zaman henüz Müslüman olmamıştı ama yeğeninin güvenliği için orada bulundu.",
         "Abbas, Medinelilere önce ciddiyetle konuştu: Peygamberimiz soyunun korunduğu bir yerdeydi, onu götürürlerse çok büyük bir sorumluluk altına girecekler, bütün Arap kabilelerinin düşmanlığını göze alacaklardı. Medineliler ise cevap olarak sadakat sözü verdi. Berâ b. Ma’rûr “Seni, ailelerimizi koruduğumuz gibi koruyacağız” dedi.",
         "Biat için Peygamberimiz şu şartları sundu: darlıkta ve bollukta dinlemek ve itaat etmek, iyiliği emredip kötülüğü yasaklamak, Allah yolunda kimsenin kınamasından korkmamak ve kendisi Medine’ye geldiğinde onu canları ve aileleri gibi korumak. Karşılığında da cennet vardı. Hemen herkes ellerini uzatıp biat etti.",
         "Biattan sonra Peygamberimiz, onlardan on iki temsilci (nakîb) seçmelerini istedi. Dokuzu Hazrec, üçü Evs kabilesindendi ve her biri kendi kabilesinden sorumlu oldu. Bir ses gizli toplantıyı bozmak istedi; Peygamberimiz “Bu Akabe’nin şeytanıdır” dedi. Ertesi sabah Kureyş durumu sorguladı ama Medineliler hacıların döndüğünü ve haberlerinin olmadığını söyledi.",
         "Bu biatın ardından Müslümanlar kafile kafile Medine’ye hicret etti; Peygamberimiz de en son Hz. Ebû Bekir ile gitti. İkinci Akabe Biatı, İslâm’ın bir devletin temeline dönüşmesinin ilk büyük adımı sayılır.",
     ],
     "dersler": ["Verilen söze sadık kalmak imanın gereğidir.", "Gizlilik ve planlama büyük işlerin başarısı için gereklidir.", "Doğru önder seçmek ve ona destek vermek toplumu kurar.", "Sorumluluğu bilerek biat etmek, samimiyetin göstergesidir."]},
    {"id": "hasanhuseyin", "tur": "dini", "emoji": "🧒", "ad": "Hz. Peygamber ve Torunları", "kaynak": "Buhârî, Edeb; Müslim",
     "ozet": [
         "Peygamberimiz (s.a.v.) kızı Hz. Fâtıma ile Hz. Ali’nin çocukları Hasan ve Hüseyin’i çok severdi. Onlar için “Bunlar benim dünyadaki güllerimdir” buyurduğu da rivayet edilir. Buhârî ve Müslim’de geçen bir hadiste Peygamberimiz, Hz. Hasan’ı omzuna alarak şöyle dua etti: “Allah’ım, ben bunu seviyorum; sen de onu sev ve onu sevenleri de sev.”",
         "Nesâî ve Ahmed b. Hanbel’de anlatılan bir olayda Peygamberimiz namaz kıldırırken secdeye vardı. Torunu Hasan ya da Hüseyin sırtına çıktı. Peygamberimiz çocuğun kendiliğinden inmesini bekleyip secdeyi uzattı. Namazdan sonra sahabîler ona bunu sorunca şöyle buyurdu: “Oğlum bana binmişti; ihtiyacını gidermeden onu aceleye getirmek istemedim.”",
         "Ebû Dâvûd ve Tirmizî’deki bir diğer rivayette Peygamberimiz hutbe okuyordu. Kırmızı gömlekleriyle yürüyen iki çocuğun tökezleyip düştüğünü gördü. Hutbeyi bırakıp minberden indi, onları kucağına aldı ve şöyle dedi: “Allah doğru söylemiş: ‘Mallarınız ve çocuklarınız bir imtihandır.’ Bu ikisini yürürken düşerken görünce sabredemedim.”",
         "Buhârî’nin Edeb bölümünde anlatılan olayda ise Ekra’ b. Hâbis, Peygamberimiz’in Hasan’ı öptüğünü görünce “Benim on çocuğum var; hiçbirini öpmedim” dedi. Peygamberimiz ona baktı ve şöyle buyurdu: “Merhamet etmeyene merhamet olunmaz.” Müslim’de aynı manada: “Allah kalbinden merhameti çıkarmışsa, ben ne yapabilirim?” cümlesi de geçer.",
         "Peygamberimiz ayrıca “Hasan ve Hüseyin cennet gençlerinin efendileridir” buyurmuştur (Tirmizî). Torunlarının eğitimine de dikkat eder, onlara güzel ahlâk ve dua öğretirdi.",
         "Bu rivayetler, Peygamberimiz’in şefkatli bir dede olduğunu gösterir. Büyük bir peygamber olmasına rağmen çocuklara vakit ayırması ve namazını bile onlara göre uzatması, merhametin İslâm ahlâkındaki yerini ortaya koyar.",
     ],
     "dersler": ["Çocuklara sevgi göstermek ve onları öpüp koklamak sünnettir.", "Merhamet, ahlâkın ve imanın temelidir.", "Büyüklük, çocuğa tahammül ve şefkat gösterebilmektir.", "Çocuklar için dua etmek ve onlarla ilgilenmek ebeveynin görevidir."]},
    {"id": "ebutalha", "tur": "dini", "emoji": "🍽️", "ad": "Ebû Talha ve Misafir", "kaynak": "Buhârî, Menâkıb; Müslim; Haşr, 9",
     "ozet": [
         "Bir gün Peygamberimiz (s.a.v.)’in yanına yorgun ve aç bir misafir geldi. Peygamberimiz hanımlarının evlerine haber gönderdi, fakat hiçbirinde yiyecek bir şey yoktu; “Bugün bu misafiri kim ağırlar? Allah ona rahmet etsin” buyurdu. Ensâr’dan Ebû Talha el-Ensârî, “Ben, ey Allah’ın Resûlü” diyerek misafiri evine götürdü. Olay Buhârî ve Müslim’de geçer.",
         "Eve vardığında hanımı Ümmü Süleym’e “Resûlullah’ın misafirini ağırla” dedi. Ümmü Süleym, evde yalnızca çocukların yemeği olduğunu söyledi. Ebû Talha şöyle bir çare buldu: “Çocukları bir şeyle oyala; akşam yemeği isterlerse uyut. Misafir gelince lambayı düzeltir gibi yap ve söndür. Yemek yiyormuşuz gibi görünürüz.”",
         "Dediklerini yaptılar. Sofraya oturdular, misafir yemeğini yedi; Ebû Talha ve hanımı ise aç yattı. Misafir bu durumun farkına varmadı. Sabah olunca Ebû Talha Peygamberimiz’e gitti. Peygamberimiz ona gülümsedi ve “Allah, bu gece sizin misafire yaptığınız davranıştan hoşnut oldu” (bir rivayette “güldü”) buyurdu.",
         "Bunun üzerine Haşr sûresi 9. ayet indi. Mealen şöyle der: “Onlar, kendileri ihtiyaç içinde olsalar bile (muhacirleri) kendilerine tercih ederler. Kim nefsinin cimriliğinden korunursa, işte kurtuluşa erenler onlardır.” Tefsirler bu ayetin Ensâr’ın genel cömertliğini anlattığını, bu olayın da onun en güzel örneklerinden olduğunu bildirir.",
         "Ensâr’ın tamamı Medine’ye gelen Muhacirleri evlerine aldı, mallarını paylaştı. Ebû Talha da bunların en cömertlerinden biriydi; Medine’de çok hurmalığı vardı ve Peygamberimiz’in teşvik ettiği sadakalar için “Berîhâ” bahçesini Allah yolunda bağışlayan oydu. Eşi Ümmü Süleym de akıl ve fedakârlığıyla tanınan bir kadındı.",
         "Bu hikâye bize misafirin bir nimet, ikramın ise ibadet olduğunu öğretir. Gerçek cömertlik, elde bol olandan vermek değil, kendi ihtiyacı varken karşıdakini öne almaktır.",
     ],
     "dersler": ["Misafire ikram etmek imanın gereğidir.", "Îsâr, yani başkasını kendine tercih etmek yüce bir ahlâktır.", "Gizli yapılan iyilik Allah katında makbuldür.", "Aile fertlerinin iyilikte birlik olması bereket getirir."]},
    {"id": "cureyc", "tur": "dini", "emoji": "🙏", "ad": "Cüreyc'in Annesi", "kaynak": "Buhârî; Müslim",
     "ozet": [
         "Peygamberimiz (s.a.v.) Buhârî ve Müslim’de geçen bir hadiste İsrâiloğulları’ndan Cüreyc adlı bir kulun hikâyesini anlatır. Cüreyc ibadete düşkün biriydi ve kendine ait bir ibadethane yapmıştı. Bir gün namaz kılarken annesi geldi ve “Cüreyc!” diye seslendi.",
         "Cüreyc kendi kendine “Ey Allah’ım, annem ve namazım” dedi ve namazına devam etti; annesine cevap vermedi. Annesi ertesi gün ve sonraki gün de aynı şekilde çağırdı; her seferinde aynı sonuç oldu. Annesi sonunda gücendi ve şöyle dedi: “Allah’ım, fâhişelerin yüzünü görmeden onu ölüm almasın.”",
         "İsrâiloğulları arasında Cüreyc’in ibadeti çok konuşuluyordu. Güzel ve fâhişe bir kadın onu kandırmak istedi; Cüreyc kabul etmedi. Kadın bir çobanla birlikte olup hamile kaldı ve doğurduğu çocuğu Cüreyc’e yükledi. Halk öfkelendi, ibadethanesini yıktı ve onu bağlayıp kadının yanına getirdi.",
         "Cüreyc önce namaz kıldı, ardından çocuğa dokunup “Ey çocuk, baban kim?” diye sordu. Bebek Allah’ın izniyle konuştu: “Babam falan çobandır.” Bunun üzerine halk pişman oldu ve ibadethaneyi altından yapmayı teklif etti; Cüreyc “Hayır, eskisi gibi topraktan yapın” dedi.",
         "Hadise göre beşikte konuşan üç bebekten biri de bu çocuktur; diğerleri Îsâ (a.s.) ve başka bir Beni İsrail bebeğidir. Bazı âlimler, bu hadisten nafile namaz kılan birinin anne babası çağırınca namazı kesip cevap vermesinin gerektiği sonucunu çıkarmıştır; çünkü anne babaya itaat farzdır, nafile ibadet ise ertelenebilir.",
         "Hadisin bir diğer mesajı, Allah’ın iftiraya uğrayan salih kulunu mutlaka kurtaracağıdır. Cüreyc, annesinin kalbini kırmanın sonucunu bir sınavla yaşadı; fakat içtenlikle Allah’a yöneldiği için Allah onu aklayıp iftiracıları utandırdı.",
     ],
     "dersler": ["Anne babaya hürmet, nafile ibadetten önce gelir.", "Anne babanın duası ve beddası kabule yakındır; onları incitmekten kaçınmak gerekir.", "Allah iftiraya uğrayan salih kulunu korur.", "İbadet, başka hakların ihmaline gerekçe olamaz."]},
    {"id": "yuzkisi", "tur": "dini", "emoji": "🕊️", "ad": "Yüz Kişiyi Öldüren Adam", "kaynak": "Buhârî, Enbiyâ 50; Müslim, Tevbe",
     "ozet": [
         "Peygamberimiz (s.a.v.) Buhârî ve Müslim’de geçen bir hadiste, İsrâiloğulları’ndan bir adamın kıssasını anlatır. Bu adam doksan dokuz kişiyi öldürmüştü. Vicdanı rahatsız oldu ve yeryüzündeki en bilgili kişiyi sordu. Ona bir rahibi gösterdiler.",
         "Adam rahibe giderek doksan dokuz kişiyi öldürdüğünü söyledi ve “Benim için tövbe var mı?” diye sordu. Rahip cahil davranıp “Hayır, yok” dedi. Adam öfkelendi, rahibi de öldürdü ve sayıyı yüze tamamladı. Sonra yine yeryüzünün en bilgilisini sordu; ona bir âlimi gösterdiler.",
         "Adam âlime yüz kişiyi öldürdüğünü söyleyip tövbesi olup olmadığını sordu. Âlim şöyle cevap verdi: “Evet, tövbe ile arasına kim girebilir? Şu şehre git; orada Allah’a ibadet eden insanlar var, sen de onlarla ibadet et. Kendi memleketine dönme; orası kötü bir yerdir.”",
         "Adam yola çıktı. Yolun yarısına varınca ölüm geldi. Rivayete göre göğsünü tövbe edeceği şehre doğru çevirmişti. Rahmet melekleri ile azap melekleri onun hakkında tartışmaya başladı. Rahmet melekleri “Tövbe edip kalbiyle Allah’a yönelerek geldi” dedi. Azap melekleri “Hiç hayır işlemedi” dedi.",
         "O sırada insan şeklinde bir melek geldi ve onlar hakem olarak kabul etti. Melek şöyle dedi: “İki yer arasındaki mesafeyi ölçün; hangisine daha yakınsa o ona aittir.” Ölçtüler ve adamın gittiği salih şehre bir karış daha yakın olduğunu gördüler. Rivayetlere göre Allah, kötü beldeye “uzaklaş”, iyi beldeye “yaklaş” diye emretti. Rahmet melekleri onu aldı.",
         "Bu hadis, tövbenin kapısının açık olduğunu gösterir. Günah ne kadar büyük olursa olsun, samimi pişmanlık ve değişim kararlılığı Allah’ın rahmetine layıktır. Ayrıca Kur’an’da Zümer 53’te Allah “Ey nefislerine karşı aşırı giden kullarım! Allah’ın rahmetinden ümit kesmeyin” buyurur. Ama hakları ve kul hakkını ödemek de tövbenin şartlarındandır; hadis âlimleri hadisten günahı hafife almak anlamı çıkarmamıştır.",
     ],
     "dersler": ["Tövbe kapısı hayatta olduğumuz sürece kapanmaz.", "Kötü çevreden uzaklaşmak tövbenin tamamlayıcısıdır.", "Rahip gibi hükümleri bilmeden fetva verenler büyük zarar verir.", "Allah’ın rahmeti, kulunun samimi yönelişine karşılık verir."]},
    {"id": "mescid", "tur": "dini", "emoji": "🏗️", "ad": "Medine'ye Giriş ve Mescid-i Nebevî", "kaynak": "Buhârî; siyer",
     "ozet": [
         "Hicretin ilk yıllarında Peygamberimiz (s.a.v.) Mekke’den ayrılıp Kuba’ya geldi. Orada birkaç gün kalıp ilk mescit olan Kuba Mescidi’ni kurdu. Sonra Medine’ye doğru yola çıktı; Cuma günü Beni Sâlim yurdunda ilk Cuma namazını kıldırdı. Ardından devesi Kasvâ’ya binip şehre girdi.",
         "Medineliler yollara dökülmüş, sevinçle onu karşılıyordu. Her kabile “Bizim yanımıza gel, malımız, canımız emrinde” diyerek devenin yularını tutmak istedi. Peygamberimiz hepsine teşekkür edip “Devenin yolunu serbest bırakın, o emir almıştır” buyurdu. Deve bir süre yürüdü, sonra Mescid-i Nebevî’nin bugünkü yerine çöküp kalktı, biraz ilerledi ve oraya geri dönüp yerleşti.",
         "O yer, Sehl ve Süheyl adlı iki yetim çocuğa ait bir hurma kurutma yeriydi. Peygamberimiz bu araziyi satın aldı. Ebû Eyyûb el-Ensârî’nin evi mescide en yakın evdi; devenin çöktüğü yerin yanındaki bu evin sahibi, Peygamberimiz’in yükünü taşıyıp evine aldı. Peygamberimiz mescit ve odaları tamamlanana kadar yaklaşık yedi ay orada misafir kaldı.",
         "Mescidin inşasına bizzat Peygamberimiz katıldı. Sahabîlerle beraber taş ve kerpiç taşıdı. Direkleri hurma kütüklerinden, çatıyı hurma dallarıyla yaptılar; zemin çıplak topraktı. Çalışırken şöyle diyorlardı: “Allah’ım, hayır ancak ahiret hayrıdır; Ensâr’a ve Muhacirler’e merhamet et.” (Buhârî)",
         "Mescid-i Nebevî yalnızca namaz kılınan bir yer değildi. Orası öğrenim yeri (Suffe), danışma meclisi, elçileri kabul yeri, yoksulların barınağı ve toplumun toplandığı merkezdi. Ayrıca Peygamberimiz Muhacirler ile Ensâr arasında kardeşlik (muâhât) tesis etti. Şehrin eski adı Yesrib, Peygamberimiz’in gelişiyle “Medînetü’n-Nebî”, yani Peygamber şehri anlamında Medine adını aldı.",
         "Bu hikâye, bir toplumun kuruluşunun ibadet, kardeşlik ve çalışma üzerine bina edildiğini gösterir.",
     ],
     "dersler": ["Önder, çalışmada ve zorlukta örnek olmalıdır.", "Mescit, toplumun ibadet, ilim ve dayanışma merkezidir.", "Allah’ın emrine teslim olmak, kişisel tercihlere üstündür.", "Kardeşlik, toplumun temelini sağlamlaştırır."]},
    {"id": "muta", "tur": "dini", "emoji": "🚩", "ad": "Mûte Savaşı", "kaynak": "Buhârî, Meğâzî 44",
     "ozet": [
         "Hicretin sekizinci yılında Peygamberimiz (s.a.v.), Bizans sınırına bağlı Busra emirine mektup götüren elçisi Hâris b. Umeyr’in öldürülmesi üzerine, üç bin kişilik bir ordu gönderdi. Elçinin öldürülmesi savaş sebebi sayılırdı. Ordunun komutası için sırasıyla üç kişi belirledi.",
         "Peygamberimiz şöyle buyurdu: “Komutan Zeyd b. Hârise’dir. O şehit düşerse Cafer b. Ebî Tâlib, o da şehit düşerse Abdullah b. Revâha komuta edecektir.” Bu sıralamayı Buhârî rivayet eder. Ordu yola çıkarken Peygamberimiz onları uğurladı ve çocuklara, kadınlara, yaşlılara, ibadet edenlere dokunulmamasını öğütledi.",
         "Müslümanlar Mûte denilen yerde karşılarına çıkan çok büyük bir orduyla karşılaştı. Rivayetlerde düşman sayısı iki yüz bin gibi büyük rakamlarla anılır; kesin sayı bilinmez ama Müslümanlardan kat kat fazlaydı. Savaşa rağmen komutanlar geri çekilmedi; Abdullah b. Revâha “Biz sayı ve güçle değil, bu dinle savaşıyoruz; ya zafer ya şehadet” diye cesaret verdi.",
         "Önce Zeyd b. Hârise sancağı taşırken şehit düştü. Sonra Cafer sancağı aldı; atının ayaklarını keserek geri dönüş umudunu bıraktığı rivayet edilir. Sağ eli, sonra sol eli kesildi; sancağı kollarıyla göğsüne bastırdı ve şehit oldu. Abdullah b. Ömer’in Buhârî’de aktardığına göre Cafer’in vücudunda doksandan fazla yara sayılmıştı. Ardından Abdullah b. Revâha sancağı aldı ve o da şehit düştü.",
         "Üç komutan da şehit olunca Sâbit b. Akram sancağı alıp Hâlid b. Velîd’e verdi. Hâlid, gün batımında ordunun yerini değiştirip safları yeniden düzenledi. Ertesi gün düşmana büyük bir ordu gelmiş gibi göründü; böylece Müslümanlar kayıpsız geri çekilebildi. Peygamberimiz bu olayı Medine’de sahabîlere haber verirken gözleri yaşlıydı; Hâlid için “Allah’ın kılıçlarından bir kılıç” dedi.",
         "Peygamberimiz, Cafer’in ailesine yemek yapılmasını emretti. Hâlid’in geri çekilişini kaçmak olarak görenlere “Hayır, bunlar tekrar saldıracak olanlardır” buyurduğu da rivayet edilir.",
         "Mûte, İslâm’ın ilk büyük kuzey seferidir ve komuta zinciri, vefa ve sabır açısından ibret doludur.",
     ],
     "dersler": ["Liderlik bir emanettir; sırayla ve ehline verilir.", "Şehitlerin ardından sabır ve bağlılık göstermek gerekir.", "Akıllıca geri çekilmek de bir stratejidir ve cesarete aykırı değildir.", "Elçiye saldırmak büyük bir haksızlıktır."]},
    {"id": "ebuzer", "tur": "dini", "emoji": "🌵", "ad": "Ebû Zer el-Gıfârî", "kaynak": "Buhârî, Menâkıb 33; Müslim",
     "ozet": [
         "Ebû Zer el-Gıfârî, Mekke ile Şam arasındaki ticaret yolunda yaşayan Gıfâr kabilesindendi. Kabilesi yol kesicilikle tanınırdı; ama Ebû Zer, putlara tapmaya karşıydı ve tek bir Allah’a inanıyordu. Mekke’de bir peygamberin çıktığını duyunca meraklandı.",
         "Buhârî ve Müslim’deki rivayete göre kardeşi Üneys’i Mekke’ye gönderdi. Üneys dönüp “Güzel ahlâkı emreden bir adam gördüm; sözü şiir değil” dedi. Ebû Zer bu bilgiyle yetinmedi, bizzat Mekke’ye gitti. Kimseye sormaya cesaret edemedi; Kâbe’de günlerce Zemzem içerek kaldı. Akşam Hz. Ali onu gördü, misafir edip eve götürdü. Ebû Zer onunla görüşmesini gizli tuttu. Peygamberimiz’e gelip İslâm’ı öğrendi ve Müslüman oldu.",
         "Peygamberimiz ona “Kavmine dön ve onlara tebliğ et; emrim gelene kadar bu gizli kalsın” dedi. Ebû Zer “Canım elinde olan Allah’a yemin ederim ki bunu müşriklerin ortasında haykıracağım” diyerek Kâbe’ye gitti ve yüksek sesle kelime-i şehâdeti okudu. Müşrikler onu dövdü. Amcası Abbas gelip “Ticaret yolunuz Gıfâr’ın topraklarından geçiyor, bu adamı öldürmeyin” dedi ve onu kurtardı. Ertesi gün tekrar aynı şeyi yaptı, yine dövüldü.",
         "Sonra memleketine dönüp insanları İslâm’a davet etti; kabilesinin birçoğu Müslüman oldu. Peygamberimiz Medine’ye hicret edince bir süre sonra o da Medine’ye geldi. Müslim’de Peygamberimiz ona şöyle buyurmuştur: “Ey Ebû Zer, seni zayıf görüyorum; kendim için sevdiğimi senin için de severim. İki kişiye bile emir olma; yetimin malına yaklaşma.”",
         "Tirmizî’de “Gök altında ve yer üstünde Ebû Zer’den daha doğru sözlü kimse yoktur” hadisi geçer. Ebû Zer dünyaya aşırı değer vermez, sade yaşar, hakkı söylemekten çekinmezdi. Hz. Osman döneminde Şam ve Medine’deki bazı tartışmalardan sonra Rebeze denilen yere gitti ve hicretin 32. yılında orada vefat etti.",
         "Hikâyesi, hakikati aramanın zahmetini ve Allah yolunda cesur konuşmanın bedelini gösterir.",
     ],
     "dersler": ["Hakikat arayışı zahmetle ve sabırla bulunur.", "Sade yaşamak ve doğru sözlü olmak güzel ahlâktır.", "İnandığı hakkı söylemekten çekinmemek cesarettir; ama hikmetle yapılmalıdır.", "Peygamberimiz’in emrini dinlemek her zaman en güvenli yoldur."]},
]

# Kur'an'ı Anlıyorum: 30 cüzün konu özeti. (cüz, kapsam, başlık, emoji, konular, ana mesaj, öne çıkan ayet, düşün)
# Kapsamlar yaygın mushaf cüz bölümlerine göredir; özetler genel çerçevedir, ayrıntı için meale bakınız.
ANLIYORUM = [
    (1, "Fâtiha ve Bakara 1-141", "Hidayet kitabı", "📖🕋🌍",
     ["Kur'an'ın müttakîlere yol gösterdiği", "İnananlar, inkâr edenler ve münafıklar", "Âdem'in yaratılışı, meleklerin secdesi, İblis", "İsrâiloğulları'na verilen nimetler ve hatırlatmalar", "İbrâhîm ve İsmâîl'in Kâbe'yi yükseltmesi"],
     "Fâtiha ile doğru yol istenir, Bakara ile bu yolun ana hatları çizilir.", "Bakara, 2: Bu kitap, kendisinde şüphe yoktur; müttakîler için yol göstericidir.", "Hidayeti Allah'tan istemek, kendi hayatında nasıl bir değişiklik gerektirir?"),
    (2, "Bakara 142-252", "Kıble ve sabır", "🧭⏳🌙",
     ["Kıblenin Kâbe'ye çevrilmesi", "Sabır ve namazla yardım dilemek", "Safa ile Merve, hac ve umre", "Ramazan orucu ve duanın kabulü", "Cihad, infak ve Tâlût ile Câlût kıssası"],
     "Ümmet, ortak bir yöne ve ortak bir değer sistemine sahip olmalıdır.", "Bakara, 186: Kullarım sana beni sorarsa, ben çok yakınım.", "Zorlukta sabır ve namaz sana nasıl güç verdi?"),
    (3, "Bakara 253 - Âl-i İmrân 92", "Âyetü'l-Kürsî ve infak", "👑💰📜",
     ["Âyetü'l-Kürsî (2:255)", "Dirilişe örnek: İbrâhîm ve kuşlar", "İnfak, faizin haram kılınması, borçların yazılması", "Bakara'nın son iki ayeti (iman ve dua)", "Âl-i İmrân başı: Meryem, Zekeriyyâ ve Îsâ"],
     "Mal, Allah yolunda harcandıkça bereketlenir; adalet ekonomide de esastır.", "Bakara, 255: Allah, kendisinden başka ilah olmayandır; diridir, her şeyi ayakta tutandır.", "Kazancının ne kadarı başkalarına dokunuyor?"),
    (4, "Âl-i İmrân 93 - Nisâ 23", "Kardeşlik ve aile", "🤝🕌👨‍👩‍👧",
     ["Sevdiğin şeyden harcamadıkça iyiliğe ermek", "Kâbe, yeryüzünün ilk ibadet evi", "Allah'ın ipine topluca sarılmak", "Uhud savaşı ve alınan dersler", "Nisâ başı: yetimler, miras ve evlenilmesi haram olanlar"],
     "Birlik, Allah'ın ipine sarılmakla mümkündür; aile hukuku adaletle kurulur.", "Âl-i İmrân, 103: Hep birlikte Allah'ın ipine sarılın, ayrılmayın.", "Birliği bozan hangi alışkanlıklardan vazgeçebilirsin?"),
    (5, "Nisâ 24-147", "Adalet ve emanet", "⚖️👩🏻🛡️",
     ["Evlilik, mehir ve kadın hakları", "Emanetleri ehline vermek, adaletle hükmetmek", "Anlaşmazlıkta Allah'a ve Resûlü'ne dönmek", "Namaz, hicret ve korku namazı", "Münafıkların halleri"],
     "Güç ve yetki bir emanettir; adalet kimin aleyhine olursa olsun uygulanır.", "Nisâ, 58: Emanetleri ehline verin; insanlar arasında hükmederken adaletle hükmedin.", "Elinde emanet olarak bulunan neler var?"),
    (6, "Nisâ 148 - Mâide 81", "Ahitler ve helal-haram", "📝🍽️⚖️",
     ["Peygamberlere iman, Îsâ'nın gerçek konumu", "Miras (kelâle) hükmü", "Mâide başı: akitlere bağlılık", "Abdest ve teyemmüm", "Kâbil-Hâbil, hırsızlık ve cezalar"],
     "Verilen söz ve yapılan sözleşmeler, imanın gereğidir.", "Mâide, 1: Ey iman edenler! Akitlerinizi yerine getirin.", "Verip de tutmadığın söz var mı?"),
    (7, "Mâide 82 - En'âm 110", "Tevhid ve tefekkür", "⭐🌌🍞",
     ["Müminlere en yakın olanların özelliği", "İçki ve kumar yasağı", "Havârîlerin istediği sofra (mâide)", "İbrâhîm'in yıldız, ay ve güneş üzerinden tevhide ulaşması", "Allah'ın yaratma delilleri"],
     "Evrene bakmak, yaratıcıyı tanımanın yoludur.", "En'âm, 79: Ben yüzümü göklerin ve yerin yaratıcısına çevirdim.", "Bu hafta evrene dikkatle baktığın bir an oldu mu?"),
    (8, "En'âm 111 - A'râf 87", "Ölçü ve uyarı", "🚫🍃🐪",
     ["Haram kılınanlar ve Allah'ın on öğüdü (6:151-153)", "Âdem ve İblis'in karşılaşması, edep ve sitre", "Cennet ve cehennem ehlinin konuşmaları", "Nûh, Hûd, Sâlih, Lût ve Şuayb kıssalarının başlangıcı"],
     "Allah'ın koyduğu sınırlar, insanı korumak içindir.", "En'âm, 151: Anne babaya iyilik edin; yoksulluk korkusuyla çocuklarınızı öldürmeyin.", "Hangi sınırları kendini korumak için koyuyorsun?"),
    (9, "A'râf 88 - Enfâl 40", "Mûsâ ve Bedir", "🌊⚔️📜",
     ["Şuayb kavminin sonu", "Mûsâ, Firavun ve sihirbazlar", "Buzağıya tapılması ve Tevrat levhaları", "Resûlullah'ın tevrat ve incildeki vasıfları", "Enfâl başı: Bedir ve yardım"],
     "Zafer, sayı ve araçla değil Allah'ın yardımıyla gelir.", "A'râf, 156: Rahmetim her şeyi kuşatmıştır.", "Çaresiz hissettiğinde nereye sığınıyorsun?"),
    (10, "Enfâl 41 - Tevbe 92", "Savaş, barış ve sadakat", "🕊️🤲🏜️",
     ["Ganimet ve savaş ahlakı", "Barış varsa barışa yönelmek", "Antlaşmalara bağlılık", "Hz. Ebû Bekir'in Sevr Mağarası'ndaki durumu (9:40)", "Tebük seferi ve zekâtın verileceği yerler"],
     "Barış esastır; sözleşmeler ve zekât toplum düzeninin temelidir.", "Tevbe, 40: Üzülme, Allah bizimle beraberdir.", "Zekât ve sadaka hayatında hangi yeri tutuyor?"),
    (11, "Tevbe 93 - Hûd 5", "Tevbe ve Yûnus", "🌱🐋🤲",
     ["Sefere katılmayanların mazereti ve Kâ'b b. Mâlik'in tevbesi", "Müminlerin özellikleri", "Resûlullah'a hitap eden son ayetler (9:128-129)", "Yûnus sûresi: kâinat ve vahiy", "Yûnus'un kavminin iman etmesi"],
     "Tevbe samimi olursa kapıları açar; Peygamber ümmetine şefkatlidir.", "Tevbe, 128: Size içinizden öyle bir peygamber geldi ki sıkıntıya düşmeniz ona ağır gelir.", "En son ne zaman gönülden tevbe ettin?"),
    (12, "Hûd 6 - Yûsuf 52", "Peygamberlerin mücadelesi", "🚢🌾⭐",
     ["Rızkı veren Allah'tır (11:6)", "Nûh, Hûd, Sâlih, İbrâhîm, Lût, Şuayb kıssaları", "“Emrolunduğun gibi dosdoğru ol” (11:112)", "Yûsuf sûresi başı: rüya, kuyu ve zindan"],
     "Yol uzun olsa da dosdoğru olmak ve Allah'a tevekkül etmek esastır.", "Hûd, 112: Emrolunduğun gibi dosdoğru ol.", "Dosdoğru olmanın en zor yeri hayatında neresi?"),
    (13, "Yûsuf 53 - İbrâhîm 52", "Sabrın sonu ve huzur", "👑⚡🌳",
     ["Yûsuf'un yükselişi ve kardeşleriyle buluşması", "Ra'd: gök gürültüsü ve melekler", "Kalpler ancak Allah'ı anmakla huzur bulur (13:28)", "İbrâhîm sûresi: şükür nimeti artırır (14:7)", "İbrâhîm'in Mekke için duası"],
     "Şükür nimeti çoğaltır; huzur, Allah'ı anmakta bulunur.", "Ra'd, 28: Dikkat edin! Kalpler ancak Allah'ı anmakla huzur bulur.", "Bugün hangi nimetler için şükredebilirsin?"),
    (14, "Hicr 1 - Nahl 128", "Kur'an'ın korunması ve nimetler", "🛡️🐝🍯",
     ["Kur'an'ı Allah'ın koruyacağı (15:9)", "Âdem ve İblis'in karşılaşması", "Allah'ın nimetleri: yağmur, hayvanlar, arı", "Adalet, iyilik ve akrabaya yardım (16:90)", "Hikmetle ve güzel öğütle davet (16:125)"],
     "İslam'ı anlatmanın yolu hikmet ve güzel sözdür.", "Nahl, 125: Rabbinin yoluna hikmetle ve güzel öğütle çağır.", "İnsanlarla konuşurken sözün ne kadar güzel?"),
    (15, "İsrâ 1 - Kehf 74", "Mi'râc ve ahlak", "🌙🕌👨‍👩‍👦",
     ["İsrâ ve Mi'râc olayı (17:1)", "Anne babaya iyilik, israf ve cimrilik yasağı", "Kur'an şifadır ve rahmettir", "Kehf: Ashâb-ı Kehf ve bahçe sahibinin örneği", "Mûsâ ile Hızır yolculuğunun başlangıcı"],
     "Ahlak kuralları, bir toplumun ayakta kalmasını sağlayan temellerdir.", "İsrâ, 23: Yalnız O'na kulluk edin; anne babaya iyilik edin.", "Anne babana bu hafta hangi iyiliği yapabilirsin?"),
    (16, "Kehf 75 - Tâhâ 135", "İlim, sabır ve Mûsâ", "🧭🏔️🔥",
     ["Mûsâ ve Hızır'ın yolculuğunun sonu", "Zülkarneyn ve Yecüc-Mecüc seddi", "Meryem sûresi: Zekeriyyâ, Meryem, Îsâ, İbrâhîm, İdrîs", "Tâhâ: Mûsâ'nın peygamberlikle görevlendirilmesi", "Âdem'in unutması ve tevbesi"],
     "Her şeyin hikmetini bilmesek de Allah'ın takdirine güvenmek gerekir.", "Tâhâ, 14: Ben Allah'ım, benden başka ilah yoktur. Bana kulluk et, beni anmak için namaz kıl.", "Anlamadığın bir olay karşısında nasıl davranıyorsun?"),
    (17, "Enbiyâ 1 - Hac 78", "Peygamberler ve hac", "🕋🧑‍🤝‍🧑📣",
     ["Enbiyâ: İbrâhîm, Lût, Nûh, Dâvûd, Süleymân, Eyyûb, Yûnus, Zekeriyyâ, Meryem", "Yunus'un “Lâ ilâhe illâ ente” duası", "Hac sûresi: kıyamet sarsıntısı", "Haccın ilan edilmesi (22:27)", "Kurban ve şükür"],
     "Bütün peygamberler aynı hakikati, tevhidi getirmiştir.", "Enbiyâ, 87: Senden başka ilah yoktur, seni tenzih ederim; ben zalimlerden oldum.", "Zorluktayken yaptığın dualar nelerdir?"),
    (18, "Mü'minûn 1 - Furkân 20", "Müminin vasıfları ve edep", "💫🕯️👗",
     ["Kurtuluşa eren müminlerin özellikleri (23:1-11)", "İnsanın yaratılış evreleri", "Nûr sûresi: iftira olayı (ifk) ve edep kuralları", "Hz. Âişe'nin aklanması", "Nûr âyeti (24:35)"],
     "Mümin; namazında huşu sahibi, boş sözden uzak, emanet ve sözüne sadık olandır.", "Mü'minûn, 1-2: Gerçekten müminler kurtuluşa erdi; onlar namazlarında huşu içindedir.", "Hangi boş işlerden kendini uzak tutuyorsun?"),
    (19, "Furkân 21 - Neml 55", "Rahmân'ın kulları", "🌿🗣️🦅",
     ["Rahmân'ın kullarının özellikleri (25:63-77)", "Şuarâ: Mûsâ, İbrâhîm, Nûh, Hûd, Sâlih, Lût ve Şuayb", "Peygamberlerin ortak çağrısı: “Allah'tan korkun”", "Neml: Süleymân, karınca ve Hüdhüd", "Sebe kraliçesinin teslimi"],
     "Rahmân'ın kulları, yeryüzünde tevazuyla yürür, cahiller laf atınca “selâm” der.", "Furkân, 63: Rahmân'ın kulları yeryüzünde alçak gönüllü yürüyenlerdir.", "Birisi seni kızdırdığında nasıl karşılık veriyorsun?"),
    (20, "Neml 56 - Ankebût 45", "Kasas ve imtihan", "🌊🧳💎",
     ["Lût kavminin helakı", "Allah'ın yaratma delilleri üzerine sorular (27:60-64)", "Kasas: Mûsâ'nın doğumu, Medyen ve peygamberlik", "Kârûn'un kibri", "Ankebût: iman imtihandan geçer, İbrâhîm ve Lût"],
     "İman, sadece söylemek değil imtihanlarla sınanmaktır.", "Ankebût, 2: İnsanlar, “İman ettik” demekle bırakılacaklarını mı sandılar?", "Hangi imtihan seni imanında güçlendirdi?"),
    (21, "Ankebût 46 - Ahzâb 30", "Rûm, Lokmân ve Hendek", "🛡️🌦️🧠",
     ["Ehli kitapla güzel yolla tartışmak", "Rûm sûresi: Bizans'ın yenilgisi ve zaferi haberi", "Lokmân'ın hikmet dolu öğütleri", "Secde sûresi: yaratılış ve ahiret", "Ahzâb: Hendek savaşı ve “Resûlullah güzel örnektir”"],
     "Zor zamanda sabır, güven ve birlik; en güzel örnek Hz. Peygamber'dir.", "Ahzâb, 21: Sizin için Allah'ın Resûlü'nde güzel bir örnek vardır.", "Peygamberimizin hangi davranışını bu hafta örnek alabilirsin?"),
    (22, "Ahzâb 31 - Yâsîn 27", "Salavat ve şükür", "🌹🏰🌾",
     ["Hz. Peygamber'in hanımları ve ev edebi", "Allah ve melekleri Peygamber'e salât eder (33:56)", "Sebe: Dâvûd, Süleymân ve Sebe halkı", "Fâtır: göklerin ve yerin yaratıcısı", "Yâsîn başı: uyarı ve elçilerin getirdiği haber"],
     "Peygamber'e salavat getirmek, sevgi ve saygının ifadesidir.", "Ahzâb, 56: Allah ve melekleri Peygamber'e salât eder; ey müminler siz de salât ve selam getirin.", "Günde kaç kez salavat getiriyorsun?"),
    (23, "Yâsîn 28 - Zümer 31", "Diriliş ve teslimiyet", "💫🔥⚖️",
     ["Yâsîn: dirilişin delilleri (36:78-83)", "Sâffât: İbrâhîm'in oğlu ile imtihanı", "Sâd: Dâvûd, Süleymân ve Eyyûb", "Zümer başı: ihlâs ve samimi kulluk", "Ölüm ve diriliş sahneleri"],
     "Allah'ın bir şeye “Ol!” demesi yeter; ihlâs kulluğun özüdür.", "Yâsîn, 82: Bir şeyi dilediğinde O'nun emri “Ol” demesidir; o da oluverir.", "Yaptığın ibadetlerde samimiyetini nasıl korursun?"),
    (24, "Zümer 32 - Fussılet 46", "Rahmetten ümit kesmeyin", "🌅🕊️🤲",
     ["Kıyamet sahneleri, cennet ve cehennem gruplarının yolculuğu", "“Rahmetimden ümit kesmeyin” (39:53)", "Mü'min (Gâfir): Firavun ailesinden gizli mümin", "Duanın önemi: “Bana dua edin, kabul edeyim” (40:60)", "Fussılet başı: Kur'an'ın Arapça indirilişi"],
     "Günahın ne kadar büyük olursa olsun Allah'ın rahmeti ondan geniştir.", "Zümer, 53: Ey kendilerine zulmeden kullarım! Allah'ın rahmetinden ümit kesmeyin.", "Kendini bağışlanmaya layık görmediğin bir günah var mı?"),
    (25, "Fussılet 47 - Câsiye 37", "Güzel söz ve danışma", "💬🗣️🌍",
     ["Fussılet: kötülüğü en güzel olanla savmak (41:34)", "Şûrâ: işlerini danışarak yapanlar (42:38)", "Zuhruf: Kur'an hikmet dolu bir kitaptır", "Duhân ve Câsiye: ahiret ve hesap", "Göklerde ve yerde Allah'ın delilleri"],
     "Kötülüğe iyilikle cevap vermek, düşmanı dosta çevirebilir.", "Fussılet, 34: İyilikle kötülük bir olmaz. Sen kötülüğü en güzel olanla sav.", "Seni üzen birine en güzel şekilde nasıl karşılık verebilirsin?"),
    (26, "Ahkâf 1 - Zâriyât 30", "Edep ve kardeşlik", "🕊️🤝🌙",
     ["Ahkâf: anne babaya iyilik ve cinlerin Kur'an'ı dinlemesi", "Muhammed ve Fetih sûreleri: Hudeybiye ve zafer müjdesi", "Hucurât: haber teyidi, gıybet, kardeşlik, üstünlük takvâdadır", "Kâf sûresi: insanın kayıt altında oluşu", "Zâriyât başı"],
     "Müminler kardeştir; üstünlük soyda değil takvâdadır.", "Hucurât, 13: Allah katında en değerliniz en çok takvâ sahibi olanınızdır.", "Dil ile verdiğin zararları düşün; kimden özür dilemeli?"),
    (27, "Zâriyât 31 - Hadîd 29", "Nimetler ve hesap", "🌹🌊⚙️",
     ["İnsan ve cinler yalnız Allah'a kulluk için yaratıldı (51:56)", "Tûr, Necm ve Kamer sûreleri", "Rahmân: “Rabbinizin hangi nimetini yalanlarsınız?”", "Vâkıa: ahirette üç grup", "Hadîd: demir, adalet ve infak"],
     "Allah'ın nimetleri sayılamayacak kadar çoktur; şükür kulluğun gereğidir.", "Zâriyât, 56: Cinleri ve insanları ancak bana kulluk etsinler diye yarattım.", "Bu gün hangi nimeti fark etmeden yaşadın?"),
    (28, "Mücâdele 1 - Tahrîm 12", "Toplum ve aile ahlakı", "🏘️📿🗓️",
     ["Mücâdele: Havle'nin şikâyeti ve Allah'ın duyması", "Haşr: Medine'de yahudi kabilesi ve sûrenin son üç ayeti", "Mümtehine ve Saff: sözle eylem uyumu", "Cum'a ve Münâfikûn: cuma namazı ve ikiyüzlülük", "Talâk ve Tahrîm: aile hukuku"],
     "Sözünün arkasında durmak; cuma namazı, birlik ve ahlak müminin ölçüsüdür.", "Saff, 2: Ey iman edenler! Yapmayacağınız şeyi niçin söylüyorsunuz?", "Söyleyip yapmadığın bir şey var mı?"),
    (29, "Mülk 1 - Mürselât 50", "Hayat bir imtihan", "🌙🌌🕋",
     ["Mülk: ölüm ve hayat bir imtihandır", "Kalem, Hâkka, Meâric: kıyamet ve hesap", "Nûh sûresi: Hz. Nûh'un çağrısı", "Cin sûresi: cinlerin Kur'an'la karşılaşması", "Müzzemmil ve Müddessir: gece namazı ve tebliğ"],
     "Ölüm ve hayat, en güzel amel kimdedir diye sınanmak içindir.", "Mülk, 2: O, hanginizin daha güzel amel edeceğini sınamak için ölümü ve hayatı yarattı.", "En güzel amel nedir, bu hafta hangisini yapabilirsin?"),
    (30, "Nebe' - Nâs (Amme cüzü)", "Namazda okunanlar", "🌅📿🤍",
     ["Nebe', Nâziât, Abese: kıyamet haberi", "Tekvîr, İnfitâr, Mutaffifîn: hesap ve ölçüde adalet", "Âlâ, Gâşiye, Fecr, Beled, Şems, Leyl, Duhâ, İnşirâh: Mekke döneminin teselli sûreleri", "Alak, Kadir, Zilzâl, Kâria: ilk vahiy ve kadir gecesi", "Fîl, Kureyş, Mâûn, Kevser, Kâfirûn, Nasr, Tebbet, İhlâs, Felak, Nâs"],
     "Kısa sûreler, namazlarda okunan ve en çok ezberlenenlerdir; tevhid ve ahlak özetidir.", "İnşirâh, 5-6: Elbette zorlukla beraber bir kolaylık vardır.", "Ezberlediğin sûreleri namazda anlayarak okumaya çalış."),
]

UMRE_KONTROL = [
    "Pasaport ve vize, uçak bileti",
    "Aşı kartı ve sağlık raporu",
    "İhram takımı (erkekler için 2 adet)",
    "Rahat, kolay çıkan terlik veya ayakkabı",
    "Kişisel ilaçlar",
    "Güneş kremi ve şemsiye",
    "Küçük bir dua ve zikir defteri",
    "Doldurulabilir su şişesi",
    "Küçük çanta (tavaf ve sa'y için)",
    "Adaptör ve powerbank",
    "Suudi riyali (nakit)",
    "Ailenin telefon numaraları ve otel adresi",
]

d = SimpleNamespace(**{k: v for k, v in dict(globals()).items() if k.isupper()})


# ======================================================================
# data/rehber.py
# ======================================================================
# Mekke ve Medine gezi rehberi. Koordinatlar yaklaşıktır, harita için kullanılır.

MEKKE = [
    {"ad": "Mescid-i Haram ve Kâbe", "lat": 21.4225, "lon": 39.8262,
     "not": "İslam'ın kıblesi. Umrede tavaf burada yapılır. Hacer-i Esved köşesi tavafın başlangıç noktasıdır.",
     "ipucu": "Kalabalığın az olduğu saatler genelde sabah namazı sonrası ve öğle sıcağıdır."},
    {"ad": "Makâm-ı İbrâhîm", "lat": 21.4224, "lon": 39.8263,
     "not": "Hz. İbrahim'in Kâbe'yi inşa ederken üzerinde durduğu taşın bulunduğu yer. Tavaf namazı mümkünse arkasında kılınır.",
     "ipucu": "Kalabalıkta namaz için başka bir uygun yer seçilebilir, mutlaka orada kılmak şart değildir."},
    {"ad": "Zemzem Kuyusu", "lat": 21.4224, "lon": 39.8265,
     "not": "Hz. Hacer ve İsmail'e ikram edilen mübarek su. Mescid içinde çeşmelerden içilebilir.",
     "ipucu": "İçerken niyet edilir, doyuncaya kadar içilip dua edilir."},
    {"ad": "Safa ve Merve (Mes'a)", "lat": 21.4237, "lon": 39.8277,
     "not": "Sa'y burada yapılır. Mescid-i Haram'a bitişik kapalı ve klimalı bir galeridir.",
     "ipucu": "Yürümekte zorlananlar için tekerlekli sandalye ve elektrikli araç hizmeti vardır."},
    {"ad": "Cennetü'l-Muallâ", "lat": 21.4290, "lon": 39.8318,
     "not": "Hz. Hatice başta olmak üzere Peygamber Efendimiz'in yakınlarının ve sahabenin medfun olduğu kabristan.",
     "ipucu": "Ziyaret saatleri ve kuralları için güncel bilgi alın."},
    {"ad": "Cebel-i Nur (Hira Mağarası)", "lat": 21.4574, "lon": 39.8579,
     "not": "İlk vahyin geldiği Hira Mağarası'nın bulunduğu dağ. Tırmanışı zordur ve yaklaşık 1-2 saat sürer.",
     "ipucu": "Sabah erken saatte, bol su ve rahat ayakkabıyla gidin. Dağa çıkmak ibadet değildir, ziyaret mahiyetindedir."},
    {"ad": "Cebel-i Sevr", "lat": 21.3794, "lon": 39.8581,
     "not": "Hicret sırasında Peygamber Efendimiz ile Hz. Ebû Bekir'in üç gün sığındığı mağaranın bulunduğu dağ.",
     "ipucu": "Tırmanışı zordur. Taksiyle kısa ziyaret tercih edilebilir."},
    {"ad": "Mina", "lat": 21.4133, "lon": 39.8893,
     "not": "Hac günlerinde şeytan taşlama ve konaklama alanı. Umre mevsiminde sakindir.",
     "ipucu": "Hac dışı zamanlarda genelde boştur."},
    {"ad": "Müzdelife", "lat": 21.3880, "lon": 39.9370,
     "not": "Haccın vakfe sonrası geceyi geçirilen mekânı. Hac ibadetinin bir parçasıdır.",
     "ipucu": "Umre için ibadet yeri değildir, ziyaret edilebilir."},
    {"ad": "Arafat", "lat": 21.3549, "lon": 39.9843,
     "not": "Haccın en önemli rüknü olan vakfenin yapıldığı alan. Rahmet Dağı (Cebel-i Rahme) buradadır.",
     "ipucu": "Umre sırasında vakfe yapılmaz; ziyaret amaçlı gidilebilir."},
]

MEDINE = [
    {"ad": "Mescid-i Nebevî", "lat": 24.4672, "lon": 39.6111,
     "not": "Peygamber Efendimiz'in kıldırdığı mescit. Burada kılınan namazın sevabı büyüktür.",
     "ipucu": "Kadınlar ve erkekler için ayrı giriş ve ziyaret saatleri vardır, güncel bilgi alın."},
    {"ad": "Ravza-i Mutahhara", "lat": 24.4672, "lon": 39.6112,
     "not": "Peygamber Efendimiz'in kabri ile minberi arasındaki bölüm. 'Cennet bahçelerinden bir bahçe' olarak anılır.",
     "ipucu": "Ravza ziyareti için Nusuk uygulamasından randevu gerekebilir."},
    {"ad": "Cennetü'l-Bakî", "lat": 24.4673, "lon": 39.6137,
     "not": "Mescid-i Nebevi'nin doğusunda, binlerce sahabenin ve Ehl-i Beyt'in medfun olduğu kabristan.",
     "ipucu": "Giriş saatleri sınırlıdır. Erkekler ve kadınlar farklı zamanlarda ziyaret eder."},
    {"ad": "Kubâ Mescidi", "lat": 24.4394, "lon": 39.6170,
     "not": "İslam'ın ilk mescididir. Hicret sırasında Peygamber Efendimiz inşasına katılmıştır.",
     "ipucu": "Evinde abdest alıp burada iki rekât namaz kılmanın sevabı büyüktür."},
    {"ad": "Kıbleteyn Mescidi", "lat": 24.4849, "lon": 39.5786,
     "not": "Kıble'nin Kudüs'ten Kâbe'ye çevrildiği ayetin nazil olduğu mescit.",
     "ipucu": "Kısa bir ziyaret yeterlidir."},
    {"ad": "Uhud Dağı ve Şehitliği", "lat": 24.5036, "lon": 39.6120,
     "not": "Uhud Savaşı'nın yapıldığı yer. Hz. Hamza başta olmak üzere 70 şehidin medfun olduğu şehitlik buradadır.",
     "ipucu": "Şehitliği ziyaret edip Fatiha okunabilir."},
    {"ad": "Yedi Mescitler (Mesâcid-i Seb'a)", "lat": 24.4800, "lon": 39.5980,
     "not": "Hendek Savaşı sırasında Müslümanların savunma yaptığı bölgedeki mescitler.",
     "ipucu": "Bölge şu an yenilenmiştir. Gidilecekse güncel bilgi alın."},
    {"ad": "Mescid-i Mikat (Zülhuleyfe, Ebyâr-ı Ali)", "lat": 24.4135, "lon": 39.5440,
     "not": "Medine'den Mekke'ye umre için gidenlerin ihrama girdiği mikat yeri.",
     "ipucu": "Medine'de kalıp sonra Mekke'ye gidecekseniz ihramı buradan alırsınız."},
]

ADAB = {
    "mekke": [
        "Kâbe'yi ilk gördüğünüzde dua edin; bu dualar kabul edilen anlardandır.",
        "Tavaf ve sa'y esnasında kalabalıkta kimseyi itmeyin ve sabırlı olun.",
        "Sıcak mevsimde sık sık zemzem içip su ihtiyacınızı giderin.",
        "Mescid-i Haram içinde fotoğraf ve selfie çekimi yasak olabilir veya ibadeti engelleyebilir; kurallara uyun.",
        "Namaz vakitlerinde tavaf alanı kapanabilir; plana namaz saatlerini dâhil edin.",
        "Otelinizin Haram'a mesafesini ve yürüyüş yolunu önceden öğrenin.",
        "Yaşlı ve hasta yakınlarınız için tekerlekli sandalye hizmetini önceden araştırın.",
    ],
    "medine": [
        "Medine ziyaretinde asıl niyet Mescid-i Nebevi'de ibadet etmek ve Peygamber Efendimiz'i ziyaret etmektir.",
        "Ravza ve Peygamber Efendimiz'in kabri yanında alçak sesle konuşun, itişmeyin.",
        "Ziyaret sırasında selam verin: 'es-Selâmü aleyke yâ Resûlallâh'.",
        "Kubâ Mescidi'nde iki rekât namaz kılmak müstehaptır.",
        "Hurma ve Medine'ye özgü hediyelik eşya için çarşıda pazarlık yapabilirsiniz.",
        "Ziyaret saatleri ve randevu kuralları sık değişir; Nusuk uygulamasından güncel bilgi alın.",
    ],
}


# ======================================================================
# data/kuran.py
# ======================================================================
# Cüz başlangıçları ve ezber için kısa sureler.

# (cüz no, başlangıç sure adı, sure no, ayet no)
CUZLER = [
    (1, "Fâtiha", 1, 1), (2, "Bakara", 2, 142), (3, "Bakara", 2, 253),
    (4, "Âl-i İmrân", 3, 93), (5, "Nisâ", 4, 24), (6, "Nisâ", 4, 148),
    (7, "Mâide", 5, 82), (8, "En'âm", 6, 111), (9, "A'râf", 7, 88),
    (10, "Enfâl", 8, 41), (11, "Tevbe", 9, 93), (12, "Hûd", 11, 6),
    (13, "Yûsuf", 12, 53), (14, "Hicr", 15, 1), (15, "İsrâ", 17, 1),
    (16, "Kehf", 18, 75), (17, "Enbiyâ", 21, 1), (18, "Mü'minûn", 23, 1),
    (19, "Furkân", 25, 21), (20, "Neml", 27, 56), (21, "Ankebût", 29, 46),
    (22, "Ahzâb", 33, 31), (23, "Yâsîn", 36, 28), (24, "Zümer", 39, 32),
    (25, "Fussilet", 41, 47), (26, "Ahkâf", 46, 1), (27, "Zâriyât", 51, 31),
    (28, "Mücâdele", 58, 1), (29, "Mülk", 67, 1), (30, "Nebe'", 78, 1),
]

# ezber için kısa sureler: sure no -> ad
KISA_SURELER = {
    1: "Fâtiha", 112: "İhlâs", 113: "Felak", 114: "Nâs", 108: "Kevser",
    110: "Nasr", 109: "Kâfirûn", 111: "Tebbet", 107: "Mâûn", 106: "Kureyş",
    105: "Fîl", 104: "Hümeze", 103: "Asr", 102: "Tekâsür", 101: "Kâria",
    100: "Âdiyât", 99: "Zilzâl", 98: "Beyyine", 97: "Kadir", 96: "Alak",
    95: "Tîn", 94: "İnşirâh", 93: "Duhâ", 92: "Leyl", 91: "Şems",
    90: "Beled", 89: "Fecr", 36: "Yâsîn", 48: "Fetih",
}


# ======================================================================
# modules/ayetler.py
# ======================================================================
# Ayet gösterimi (ortak). Metin ve meal api.alquran.cloud'dan, ses Mişarî Râşid el-Afâsî.


# ----- Okunuş (Arapça -> Türkçe harfli yaklaşık okunuş) -----
_FATHA, _KASRA, _DAMMA = "\u064E", "\u0650", "\u064F"
_SUKUN, _SUKUN2, _SHADDA = "\u0652", "\u06E1", "\u0651"
_TAN_F, _TAN_K, _TAN_D = "\u064B", "\u064D", "\u064C"
_DAGGER, _SMALL_WAW, _SMALL_YA = "\u0670", "\u06E5", "\u06E6"
_SILENT = {"\u06DF", "\u06E0"}
_HAMZALAR = set("ءأإؤئ")
_CONS = {
    "ب": "b", "ت": "t", "ث": "s", "ج": "c", "ح": "h", "خ": "h", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
    "س": "s", "ش": "ş", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "'", "غ": "g", "ف": "f", "ق": "k",
    "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "v", "ي": "y", "ة": "t",
    "ء": "'", "أ": "'", "إ": "'", "ؤ": "'", "ئ": "'",
}
_THICK = set("خصضطظغق")
_SEMI = set("رعح")
_LETTERS = set(_CONS) | set("اىٱآـ")
_MARKS = {_FATHA, _KASRA, _DAMMA, _SUKUN, _SUKUN2, _SHADDA, _TAN_F, _TAN_K, _TAN_D, _DAGGER, _SMALL_WAW, _SMALL_YA, "\u0653"} | _SILENT
_LONG = {"f": "â", "k": "î", "d": "û"}
# Sûre başındaki harfler (huruf-ı mukattaa) harf adlarıyla okunur
_MUKATTAA = {"يس": "Yâ-sîn", "الم": "Elif-lâm-mîm", "حم": "Hâ-mîm", "طه": "Tâ-hâ"}


def _parse(word):
    ent = []
    for ch in word:
        if ch in _LETTERS:
            ent.append([ch, set()])
        elif ch in _MARKS and ent:
            ent[-1][1].add(_SUKUN if ch == _SUKUN2 else ch)
    return ent


def _kind(m):
    if _TAN_F in m:
        return "tf"
    if _TAN_K in m:
        return "tk"
    if _TAN_D in m:
        return "td"
    if _FATHA in m:
        return "f"
    if _KASRA in m:
        return "k"
    if _DAMMA in m:
        return "d"
    return None


def _kelime(ent, ayet_basi, ayet_sonu):
    out, n = [], len(ent)
    vowpos = None     # son kısa ünlünün out içindeki yeri
    prev = None       # önceki ünsüzün hareke türü
    tanpos = None
    allah_a = False
    bas = True
    i = 0
    while i < n:
        c, m = ent[i]
        # --- vasl elifi ---
        if c == "ٱ":
            if i + 1 < n and ent[i + 1][0] == "ل" and _SHADDA in ent[i + 1][1]:
                out.append(("e" if (i == 0 and ayet_basi) else "") + "l-")
                ent[i + 1][1].discard(_SHADDA)
                i += 1
                prev = None
                continue
            if i + 1 < n and ent[i + 1][0] == "ل":
                n3 = ent[i + 2] if i + 2 < n else None
                if n3 and _SHADDA in n3[1] and n3[0] in "تثدذرزسشصضطظلن":
                    if n3[0] == "ل" and i + 3 < n and ent[i + 3][0] == "ه":
                        out.append("A" if (i == 0 and ayet_basi) else "")
                    else:
                        out.append(("e" if (i == 0 and ayet_basi) else "") + _CONS[n3[0]] + "-")
                        n3[1].discard(_SHADDA)
                else:
                    out.append("el-" if (i == 0 and ayet_basi) else "l-")
                i += 2
                prev = None
                continue
            if i == 0 and ayet_basi:
                nxt = ent[i + 2] if i + 2 < n else None
                out.append("u" if (nxt and _DAMMA in nxt[1]) else "i")
            i += 1
            continue
        # --- elif ---
        if c == "ا":
            if _SILENT & m:
                pass
            elif prev == "f" and vowpos is not None:
                out[vowpos] = "â"
            elif _kind(m) and i == 0:
                out.append({"f": "e", "k": "i", "d": "u"}.get(_kind(m), ""))
            i += 1
            continue
        if c == "آ":
            if prev == "f" and vowpos is not None:
                out[vowpos] = "â"
            else:
                out.append(("" if bas else "'") + "â")
            prev = None
            i += 1
            continue
        if c == "ـ":
            if _DAGGER in m:
                if prev in ("f", "k", "d") and vowpos is not None:
                    out[vowpos] = _LONG[prev]
                else:
                    out.append("â")
            i += 1
            continue
        if c == "ى":
            if prev in ("f", "k") and vowpos is not None and not (_kind(m) or _SHADDA in m):
                out[vowpos] = _LONG[prev]
                i += 1
                continue
        # --- uzatma harfleri ---
        plain = not (m & {_FATHA, _KASRA, _DAMMA, _SUKUN, _SHADDA, _TAN_F, _TAN_K, _TAN_D, _DAGGER})
        if c == "و" and plain and prev == "d" and vowpos is not None and not (_SMALL_WAW in m):
            out[vowpos] = "û"
            i += 1
            continue
        if c == "ي" and plain and prev == "k" and vowpos is not None:
            out[vowpos] = "î"
            i += 1
            continue
        # --- ünsüz ---
        k = _kind(m)
        c0 = _CONS.get(c, "y")
        if c in _HAMZALAR or c == "ع":
            if bas:
                c0 = ""
            elif i == 1 and ent[0][0] in "وف" and _FATHA in ent[0][1] and c in _HAMZALAR:
                out.append(" ")
                c0 = ""
        # Allah: lam + şedde + fetha, ardından he
        if c == "ل" and i > 0 and ent[i - 1][0] in "لٱ" and _SHADDA in m and (k == "f" or _DAGGER in m) and i + 1 < n and ent[i + 1][0] == "ه":
            out.append("llâ")
            bas = False
            vowpos = None
            prev = None
            allah_a = True
            i += 1
            continue
        double = _SHADDA in m and not (i == 0)
        out.append(c0 * 2 if double else c0)
        bas = False
        # sonraki ünsüz kalın mı?
        nxt_thick = False
        for j in range(i + 1, n):
            if ent[j][0] in _CONS:
                nxt_thick = ent[j][0] in _THICK
                break
        base = k[-1] if k else None  # tf -> f
        vow = None
        if k in ("f", "tf") or (k is None and _DAGGER in m):
            if c in _HAMZALAR or c == "ء":
                vow = "e"
            elif c == "ه" and allah_a:
                vow = "a"
            else:
                vow = "a" if (c in _THICK or c in _SEMI or nxt_thick) else "e"
            base = "f"
        elif k in ("k", "tk"):
            vow = "ı" if c in _THICK else "i"
        elif k in ("d", "td"):
            vow = "u" if (c in _THICK or c in _SEMI or c in _HAMZALAR or (c == "ه" and allah_a)) else "ü"
        allah_a = False
        if vow is not None:
            if k and k.startswith("t"):
                out.append(vow + "n")
                tanpos = len(out) - 1
                vowpos = None
            else:
                if _DAGGER in m:
                    vow = "â"
                elif _SMALL_WAW in m:
                    vow = "û"
                elif _SMALL_YA in m:
                    vow = "î"
                out.append(vow)
                vowpos = len(out) - 1
            prev = base if not (k and k.startswith("t")) else k
        else:
            prev = None
            vowpos = None
        i += 1
    if ayet_sonu:
        if tanpos is not None and tanpos == len(out) - 1:
            out.pop()
        elif vowpos is not None and vowpos == len(out) - 1 and out[vowpos] in ("a", "e", "i", "ı", "u", "ü"):
            out.pop()
    return "".join(out)


def okunus(text, sure_no=0, ayet_no=0):
    """Ayetin Arapça metninden Türkçe harflerle yaklaşık okunuş üretir."""
    if sure_no:
        text = strip_bismillah(text, sure_no, ayet_no)
    sade = "".join(ch for ch in text.replace("ٱ", "ا") if ch in _LETTERS)
    if sade in _MUKATTAA:
        return _MUKATTAA[sade]
    kelimeler = text.split()
    parcalar = []
    for wi, w in enumerate(kelimeler):
        ent = _parse(w)
        if not ent:
            continue
        s = _kelime(ent, wi == 0, wi == len(kelimeler) - 1)
        if parcalar and ent[0][0] == "ٱ":
            parcalar[-1] += "'" + s
        else:
            parcalar.append(s)
    r = " ".join(parcalar).replace("  ", " ").strip()
    ilk = "İ" if r[:1] == "i" else r[:1].upper()
    return ilk + r[1:]


@st.cache_data(show_spinner=False)
def okunus_c(text: str, sure_no: int, ayet_no: int) -> str:
    return okunus(text, sure_no, ayet_no)


BESMELE = "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ"
EDITIONS = "quran-uthmani,tr.diyanet,ar.alafasy"
KARILER = {
    "Abdurrahman es-Sudais (Mescid-i Haram imamı)": "ar.abdurrahmaansudais",
    "Suud eş-Şureym (Mescid-i Haram imamı)": "ar.saoodshuraym",
    "Mahir el-Muaykılî (Mescid-i Haram imamı)": "ar.mahermuaiqly",
    "Mişarî Râşid el-Afâsî": "ar.alafasy",
}
VARSAYILAN_KARI = "ar.alafasy"
_KARI_BITRATE = {"ar.abdurrahmaansudais": 192, "ar.saoodshuraym": 64, "ar.mahermuaiqly": 128, "ar.alafasy": 128}


def editions(kari: str) -> str:
    return f"quran-uthmani,tr.diyanet,{kari}"


def kari_sec() -> str:
    adlar = list(KARILER)
    kayit = get_prog("kari", adlar[0])
    ix = adlar.index(kayit) if kayit in adlar else 0
    ad = st.selectbox("Okuyan imam", adlar, index=ix, key="kari_sec")
    if ad != kayit:
        set_prog("kari", ad)
    return KARILER[ad]


def ayet_yukle(yol: str, kari: str):
    """Ayet, meal ve seçilen imamın sesini getirir. İmam sesi yoksa Afâsî'ye döner."""
    try:
        return api_get(f"{yol}/editions/{editions(kari)}")
    except Exception:
        if kari == VARSAYILAN_KARI:
            raise
        st.warning("Seçilen imamın sesi şu an alınamadı, Mişarî Râşid el-Afâsî sesi kullanılıyor.")
        return api_get(f"{yol}/editions/{editions(VARSAYILAN_KARI)}")


_OYNATICI = """
<style>
:root{color-scheme:light dark}
body{margin:0;font-family:system-ui,sans-serif;color:#222;background:transparent}
@media (prefers-color-scheme:dark){body{color:#eee}}
.r{display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap}
button,select{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid #8886;background:#8881;color:inherit;cursor:pointer}
#lbl{font-weight:700;margin-bottom:6px}
audio{width:100%}
</style>
<div id="lbl"></div>
<audio id="a" controls preload="none"></audio>
<div class="r">
  <button id="p">◀ Önceki ayet</button>
  <button id="n">Sonraki ayet ▶</button>
  <select id="v"><option value="0.75">0.75x</option><option value="1" selected>1x</option><option value="1.25">1.25x</option></select>
</div>
<script>
const D=__DATA__;let i=D.b;const a=document.getElementById('a'),l=document.getElementById('lbl');
function show(auto){a.src=D.u[i];l.textContent=D.l[i]+'  ('+(i+1)+'/'+D.u.length+')';a.playbackRate=+document.getElementById('v').value;if(auto)a.play().catch(()=>{});}
a.onended=()=>{if(i<D.u.length-1){i++;show(true);}};
document.getElementById('p').onclick=()=>{if(i>0){i--;show(true);}};
document.getElementById('n').onclick=()=>{if(i<D.u.length-1){i++;show(true);}};
document.getElementById('v').onchange=e=>{a.playbackRate=+e.target.value;};
a.onplay=()=>{a.playbackRate=+document.getElementById('v').value;};
show(false);
</script>
"""


def oynatici(urls, etiketler, bas=0):
    """Ayet seslerini sırayla çalan basit oynatıcı."""
    import streamlit.components.v1 as components

    veri = json.dumps({"u": urls, "l": etiketler, "b": bas}, ensure_ascii=False).replace("</", "<\\/")
    components.html(_OYNATICI.replace("__DATA__", veri), height=170)


OKUNUS_NOT = (
    "Okunuş, Arapça metinden otomatik üretilen yaklaşık bir yazıya çevirisidir. Med, idgam, ihfâ, kalkale gibi "
    "tecvid kurallarını tam yansıtmaz. Doğru telaffuz için sesi dinleyin ve bir hocadan öğrenin."
)


def _ayet_karti(ar, tr, audio_url, sure_no, ayet_in_sure, sec):
    with st.container(border=True):
        metin = strip_bismillah(ar["text"], sure_no, ayet_in_sure)
        arabic(metin, 2.0)
        if sec["okunus"]:
            st.markdown(f"*{okunus_c(ar['text'], sure_no, ayet_in_sure)}*")
        if sec["meal"] and tr["text"]:
            st.markdown(f"**{sure_no}:{ayet_in_sure}** — {tr['text']}")
        else:
            st.caption(f"{sure_no}:{ayet_in_sure}")
        if sec["ses"] and audio_url:
            st.audio(audio_url)


def _ay_git(k, d, mx):
    st.session_state[k] = min(max(st.session_state.get(k, 1) + d, 1), mx)


def _ay_alt(key, sayfa, sayfa_sayisi):
    if sayfa_sayisi <= 1:
        return
    k = f"{key}_sayfa"
    c1, c2, c3 = st.columns([1, 1, 1])
    c1.button("◀ Önceki sayfa", key=f"cz_ayonc_{key}", on_click=_ay_git, args=(k, -1, sayfa_sayisi), disabled=sayfa <= 1, use_container_width=True)
    c2.markdown(f"<div style='text-align:center;padding-top:.5rem'><b>{sayfa} / {sayfa_sayisi}</b></div>", unsafe_allow_html=True)
    c3.button("Sonraki sayfa ▶", key=f"cz_aysnr_{key}", on_click=_ay_git, args=(k, 1, sayfa_sayisi), disabled=sayfa >= sayfa_sayisi, use_container_width=True)


def ayet_listesi(ayetler_ar, ayetler_tr, ayetler_ses, sayfa_boyutu=10, key="ay", hepsi_acik=False):
    """Ayetleri sayfalayarak gösterir. Okunuş, meal ve ses açılıp kapatılabilir."""
    toplam = len(ayetler_ar)
    if hepsi_acik:
        sec = {"okunus": True, "meal": True, "ses": True}
        akis = True
    else:
        c1, c2, c3, c4 = st.columns(4)
        sec = {
            "okunus": c1.checkbox("Okunuş", value=True, key=f"{key}_o"),
            "meal": c2.checkbox("Meal", value=True, key=f"{key}_m"),
            "ses": c3.checkbox("Ses", value=True, key=f"{key}_s"),
        }
        akis = c4.checkbox("Akış modu", value=False, key=f"{key}_a", help="Ayetleri kartsız, kesintisiz okuma düzeninde gösterir")
    sayfa_sayisi = max(1, (toplam + sayfa_boyutu - 1) // sayfa_boyutu)
    sayfa = st.number_input("Sayfa", 1, sayfa_sayisi, 1, key=f"{key}_sayfa") if sayfa_sayisi > 1 else 1
    st.caption(f"{toplam} ayet · sayfa {sayfa}/{sayfa_sayisi}")
    if sec["okunus"]:
        st.caption(OKUNUS_NOT)
    bas = (sayfa - 1) * sayfa_boyutu
    if sec["ses"]:
        sesli = [(t_s.get("audio"), f"{a['surah']['englishName']} {a['numberInSurah']}") for a, t_s in zip(ayetler_ar, ayetler_ses) if t_s.get("audio")]
        if sesli:
            st.markdown("**Sırayla dinle** (bu sayfadan başlar, sonraki ayetlere kendiliğinden geçer)")
            oynatici([x[0] for x in sesli], [x[1] for x in sesli], min(bas, len(sesli) - 1))
    dilim = list(zip(ayetler_ar[bas:bas + sayfa_boyutu], ayetler_tr[bas:bas + sayfa_boyutu], ayetler_ses[bas:bas + sayfa_boyutu]))

    if akis:
        ar_parca, ok_parca = [], []
        kq = _kuran_metni()
        for a, t, s in dilim:
            sn, an = a["surah"]["number"], a["numberInSurah"]
            if an == 1:
                ar_parca.append(f'<div class="cz-sure">{kq["ad"][sn - 1]} · <small>{kq["tr"][sn - 1]}</small></div>')
                if sn not in (1, 9):
                    ar_parca.append(f'<div class="cz-bes">{BESMELE}</div>')
                    ok_parca.append(f"<b>{kq['tr'][sn - 1]}</b> " + okunus(BESMELE))
            ar_parca.append(f'{strip_bismillah(a["text"], sn, an)} <span class="cz-no">﴿{str(an).translate(_AR_RAKAM)}﴾</span> ')
            ok_parca.append(f"{okunus_c(a['text'], sn, an)} <sup>({an})</sup>")
        st.markdown(f'<div class="ar cz-metin" style="font-size:{st.session_state.get("cuz_boy", 2.2)}rem">{"".join(ar_parca)}</div>', unsafe_allow_html=True)
        if sec["okunus"]:
            st.markdown("<div style='line-height:1.9;font-size:1.05rem'><i>" + " ".join(ok_parca) + "</i></div>", unsafe_allow_html=True)
        if sec["meal"]:
            meal_parca = [f"<b>{a['numberInSurah']}.</b> {t['text']}" for a, t, s_ in dilim if t.get("text")]
            if meal_parca:
                st.markdown("<div style='line-height:1.8;font-size:1rem;margin-top:.6rem'>" + " ".join(meal_parca) + "</div>", unsafe_allow_html=True)
        _ay_alt(key, sayfa, sayfa_sayisi)
        return

    for a, t, s in dilim:
        sure_no = a["surah"]["number"]
        ayet_no = a["numberInSurah"]
        if ayet_no == 1 and sure_no not in (1, 9):
            st.markdown(
                f"<div style='text-align:center;margin-top:8px'><b>{a['surah']['englishName']}</b> Sûresi</div>",
                unsafe_allow_html=True,
            )
            arabic(BESMELE, 1.8, center=True)
            if sec["okunus"]:
                st.markdown(f"<div style='text-align:center'><i>{okunus(BESMELE)}</i></div>", unsafe_allow_html=True)
        _ayet_karti(a, t, s.get("audio"), sure_no, ayet_no, sec)
    _ay_alt(key, sayfa, sayfa_sayisi)


# ======================================================================
# modules/elifba.py
# ======================================================================
def _harf_karti(h):
    harf, ad, ses, kalin, ipucu = h
    a, b, c, d = sekiller(harf)
    with st.container(border=True):
        st.markdown(f'<div class="ar" style="font-size:3.2rem;text-align:center">{harf}</div>', unsafe_allow_html=True)
        st.markdown(f"<div style='text-align:center'><b>{ad}</b> · <code>{ses}</code></div>", unsafe_allow_html=True)
        st.markdown(
            f'<div class="ar" style="font-size:1.6rem;text-align:center;direction:rtl">{d} &nbsp; {c} &nbsp; {b} &nbsp; {a}</div>',
            unsafe_allow_html=True,
        )
        st.caption("sonda · ortada · başta · ayrı")
        if ipucu:
            with st.expander("Okuyuş ipucu"):
                st.write(ipucu)


def _harfler():
    st.write("28 harfin adı, sesi ve yazılış şekillerine bakın. Bazı harfler (ا د ذ ر ز و) kendinden sonraki harfe bağlanmaz.")
    for i in range(0, len(HARFLER), 4):
        cols = st.columns(4)
        for col, h in zip(cols, HARFLER[i:i + 4]):
            with col:
                _harf_karti(h)


def _harekeler():
    st.write("Harekeler, harfin nasıl okunacağını gösteren işaretlerdir.")
    rows = []
    for isaret, ad, ok, ac in HAREKELER:
        rows.append(f"| ب{isaret} | {ad} | {ok} | {ac} |")
    st.markdown("| Örnek | Ad | Okunuş | Açıklama |\n|---|---|---|---|\n" + "\n".join(rows))
    st.divider()
    st.subheader("Harekeli okuma")
    secenek = [h for h in HARFLER if h[0] != "ا"]
    ad = st.selectbox("Harf seçin", [f"{h[0]}  {h[1]}" for h in secenek])
    h = secenek[[f"{x[0]}  {x[1]}" for x in secenek].index(ad)]
    harf, hadi, ses, kalin, _ = h
    sesliler = ("a", "ı", "u") if kalin else ("e", "i", "u")
    cols = st.columns(3)
    for col, (isaret, ad2), sesli in zip(cols, [("َ", "Üstün"), ("ِ", "Esre"), ("ُ", "Ötre")], sesliler):
        with col, st.container(border=True):
            st.markdown(f'<div class="ar" style="font-size:3rem;text-align:center">{harf}{isaret}</div>', unsafe_allow_html=True)
            st.markdown(f"<div style='text-align:center'>{ad2}: <b>{ses}{sesli}</b></div>", unsafe_allow_html=True)
    st.caption("Okunuşlar Türkçe harflerle yaklaşıktır; tam telaffuz için bir hocadan dinlemeniz önerilir.")


def _yeni_soru():
    ss = st.session_state
    ss.eq_harf = random.choice(HARFLER)
    ss.eq_sekil = random.randint(0, 3)
    dogru = ss.eq_harf[1]
    yanlis = random.sample([h[1] for h in HARFLER if h[1] != dogru], 3)
    secenek = yanlis + [dogru]
    random.shuffle(secenek)
    ss.eq_secenek = secenek
    ss.eq_kontrol = False
    ss.eq_n = ss.get("eq_n", 0) + 1


def _alistirma():
    ss = st.session_state
    ss.setdefault("eq_dogru", 0)
    ss.setdefault("eq_toplam", 0)
    if "eq_harf" not in ss:
        _yeni_soru()

    en_iyi = get_prog("elifba_en_iyi", 0)
    c1, c2, c3 = st.columns(3)
    c1.metric("Doğru", ss.eq_dogru)
    c2.metric("Toplam", ss.eq_toplam)
    c3.metric("En iyi seri skoru", en_iyi)

    harf = ss.eq_harf
    gosterim = sekiller(harf[0])[ss.eq_sekil]
    sekil_ad = ["Ayrı", "Başta", "Ortada", "Sonda"][ss.eq_sekil]
    st.markdown(f'<div class="ar" style="font-size:5rem;text-align:center">{gosterim}</div>', unsafe_allow_html=True)
    st.markdown(f"<div style='text-align:center'>Yazılış şekli: {sekil_ad}</div>", unsafe_allow_html=True)

    secim = st.radio("Bu harfin adı nedir?", ss.eq_secenek, index=None, key=f"eq_radio_{ss.eq_n}")
    if not ss.eq_kontrol:
        if st.button("Kontrol et", disabled=secim is None):
            ss.eq_kontrol = True
            ss.eq_toplam += 1
            if secim == harf[1]:
                ss.eq_dogru += 1
                ss.eq_sonuc = True
                if ss.eq_dogru > en_iyi:
                    set_prog("elifba_en_iyi", ss.eq_dogru)
            else:
                ss.eq_sonuc = False
            st.rerun()
    else:
        if ss.eq_sonuc:
            st.success("Doğru! 🎉")
        else:
            st.error(f"Yanlış. Doğru cevap: {harf[1]}")
        if st.button("Sonraki soru"):
            _yeni_soru()
            st.rerun()
    if st.button("Skoru sıfırla"):
        ss.eq_dogru = 0
        ss.eq_toplam = 0
        _yeni_soru()
        st.rerun()


# ---------- Elifba Yolu: Diyanet "Elif-Ba" kitabının sırasına göre ----------
# Sıra: harfler (benzer şekilli gruplar, ilk grupta harekeler de) -> med -> cezm -> şedde
# -> tenvin -> peygamber isimleri -> Lafzatullah (ince/kalın) -> okuma sayfaları -> sınav.
# Harflerden sonra: harflerin birleşmesi ve birleşik kelime okuma alıştırmaları (Diyanet kitabındaki gibi), med'den önce.
EY_KEY = "elifba_kitap2"  # 18 aşamalı sıra (eski 15 aşamalı kayıt "elifba_kitap" ilk açılışta taşınır)
EY_GRUPLAR = ["ابتث", "جحخ", "دذرز", "سشصض", "طظعغ", "فقكل", "منهوي"]
_HARF = {h[0]: h for h in HARFLER}
_EY_G = [[_HARF[c] for c in s] for s in EY_GRUPLAR]
EY_ASAMALAR = [{"id": i, "tip": "harf", "grup": i, "ad": f"Harfler {i + 1}"} for i in range(7)] + [
    {"id": 7, "tip": "birlesme", "ad": "Harflerin birleşmesi"},
    {"id": 8, "tip": "okuma_k", "ad": "Birleşik kelime okuma"},
    {"id": 9, "tip": "med", "ad": "Med harfleri (ا و ي)"},
    {"id": 10, "tip": "cezm", "ad": "Cezm"},
    {"id": 11, "tip": "sedde", "ad": "Şedde"},
    {"id": 12, "tip": "tenvin", "ad": "Tenvin"},
    {"id": 13, "tip": "peygamber", "ad": "Peygamber isimleri"},
    {"id": 14, "tip": "lafz", "ad": "Lafzatullah (ince ve kalın)"},
    {"id": 15, "tip": "ifade", "ad": "İfade okuma (dua ve zikirler)"},
    {"id": 16, "tip": "sure", "ad": "Okuma sayfaları (Fâtiha, Kevser, Asr, İhlâs)"},
    {"id": 17, "tip": "sinav", "ad": "Elifba sınavı"},
]
EY_ASAMALAR[0]["ad"] = "Harfler 1 ve harekeler"

# (Arapça, okunuş, anlam)
EY_KELIME = {
    "med": [("بَاب", "bâb", "kapı"), ("نُور", "nûr", "ışık"), ("كِتَاب", "kitâb", "kitap"), ("قَالَ", "kâle", "dedi"), ("دِين", "dîn", "din")],
    "cezm": [("شَمْس", "şems", "güneş"), ("يَوْم", "yevm", "gün"), ("بَحْر", "bahr", "deniz"), ("نَجْم", "necm", "yıldız"), ("عِلْم", "ilm", "ilim, bilgi"), ("قَلْب", "kalb", "kalp")],
    "sedde": [("رَبّ", "rabb", "rab, terbiye eden"), ("حَقّ", "hakk", "hak, gerçek"), ("أُمّ", "umm", "anne"), ("ثُمَّ", "summe", "sonra"), ("مُحَمَّد", "muhammed", "Hz. Muhammed"), ("ظَنَّ", "zanne", "sandı")],
    "tenvin": [
        ("كِتَابٌ", "kitâbun", "kitap"), ("قَلَمٌ", "kalemun", "kalem"), ("بَيْتٌ", "beytun", "ev"),
        ("نُورٌ", "nûrun", "ışık"), ("مَاءٌ", "mâ'un", "su"), ("سَلَامٌ", "selâmun", "selam, barış"),
        ("قُرْآنٌ", "kur'ânun", "okunan, Kur'an"), ("إِنْسَانٌ", "insânun", "insan"), ("مَسْجِدٌ", "mescidun", "mescit"),
    ],
    "peygamber": [
        ("آدَم", "Âdem", "ilk insan ve ilk peygamber"), ("نُوح", "Nûh", "tufan peygamberi"),
        ("إِبْرَاهِيم", "İbrâhîm", "Kâbe'yi inşa eden peygamber"), ("إِسْمَاعِيل", "İsmâ'îl", "İbrâhîm'in oğlu"),
        ("يُوسُف", "Yûsuf", "kıssası Kur'an'da anlatılan peygamber"), ("دَاوُود", "Dâvûd", "Zebur verilen peygamber"),
        ("سُلَيْمَان", "Süleymân", "Dâvûd'un oğlu, hükümdar peygamber"), ("مُوسَى", "Mûsâ", "Tevrat verilen peygamber"),
        ("عِيسَى", "Îsâ", "İncil verilen peygamber"), ("مُحَمَّد", "Muhammed", "son peygamber"),
    ],
}
EY_KELIME["birlesik"] = [
    ("كَتَبَ", "ketebe", "yazdı"), ("وَلَدَ", "veleda", "doğurdu"), ("عَلِمَ", "alime", "bildi"), ("فَهِمَ", "fehime", "anladı"),
    ("شَرِبَ", "şeribe", "içti"), ("سَمِعَ", "semi'a", "işitti"), ("جَلَسَ", "celese", "oturdu"), ("ذَهَبَ", "zehebe", "gitti"),
    ("خَرَجَ", "harece", "çıktı"), ("دَخَلَ", "dehale", "girdi"), ("نَزَلَ", "nezele", "indi"), ("فَتَحَ", "fetehe", "açtı"),
    ("خَلَقَ", "halaka", "yarattı"), ("حَفِظَ", "hafıza", "korudu, ezberledi"), ("لَكَ", "leke", "sana"), ("لَهُ", "lehû", "ona, onun için"),
]
EY_KELIME["ifade"] = [
    ("بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ", "bismillâhirrahmânirrahîm", "Rahmân ve Rahîm olan Allah'ın adıyla"),
    ("الْحَمْدُ لِلَّهِ", "elhamdülillâh", "hamd Allah'a mahsustur"),
    ("سُبْحَانَ اللَّهِ", "sübhânallâh", "Allah her eksiklikten uzaktır"),
    ("اللَّهُ أَكْبَرُ", "Allâhü ekber", "Allah en büyüktür"),
    ("لَا إِلَٰهَ إِلَّا اللَّهُ", "lâ ilâhe illallâh", "Allah'tan başka ilah yoktur"),
    ("مَا شَاءَ اللَّهُ", "mâşâallâh", "Allah'ın dilediği olur"),
    ("إِنْ شَاءَ اللَّهُ", "inşâallâh", "Allah dilerse"),
    ("أَسْتَغْفِرُ اللَّهَ", "estağfirullâh", "Allah'tan bağışlanma dilerim"),
    ("السَّلَامُ عَلَيْكُمْ", "esselâmü aleyküm", "selam sizin üzerinize olsun"),
    ("لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللَّهِ", "lâ havle ve lâ kuvvete illâ billâh", "güç ve kuvvet ancak Allah'ladır"),
    ("صَلَّى اللَّهُ عَلَيْهِ وَسَلَّمَ", "sallallâhü aleyhi ve sellem", "Allah ona salât ve selam etsin"),
]
_EY_TUM = [k for ad, l in EY_KELIME.items() if ad != "ifade" for k in l]

# (soru, Arapça, doğru, [yanlışlar], açıklama)
EY_CEZM_S = [
    ("Harfin üzerindeki bu işaret (ْ) ne yapar?", "بْ", "Harfi sessiz okutur", ["Harfi uzatır", "Harfi iki kez okutur", "“e” sesi verir"], "Cezm (sükûn) harfi sesli değil, sessiz okutur."),
    ("Bu nasıl okunur?", "أَبْ", "eb", ["be", "ebe", "bi"], "Hemze üstünle “e”, be cezmli olduğu için sadece “b”: eb."),
    ("Bu nasıl okunur?", "كُتْ", "kut", ["kit", "tuk", "kat"], "Kef ötreyle “ku”, te cezmli olduğu için “t”: kut."),
]
EY_SEDDE_S = [
    ("Harfin üzerindeki bu işaret (ّ) ne yapar?", "بَّ", "Harfi iki kez, vurgulu okutur", ["Harfi sessiz okutur", "Harfi uzatır", "Hiçbir şey yapmaz"], "Şedde harfi iki harf gibi okutur."),
    ("Bu nasıl okunur?", "بَّ", "bbe", ["be", "eb", "bi"], "Şeddeli be iki kez okunur: bbe."),
    ("Bu nasıl okunur?", "رَبَّ", "rabbe", ["rabe", "rebbe", "rabb"], "Ra üstünle “ra”, şeddeli be “bbe”: rabbe."),
]

# (Arapça, tür, anlam, neden)
EY_LAFZ = [
    ("قَالَ ٱللَّهُ", "Kalın", "Allah dedi", "Önündeki harf üstünlü"),
    ("وَٱللَّهُ", "Kalın", "Allah", "Önündeki vav üstünlü"),
    ("رَسُولُ ٱللَّهِ", "Kalın", "Allah'ın elçisi", "Önündeki lam ötreli"),
    ("بِسْمِ ٱللَّهِ", "İnce", "Allah'ın adıyla", "Önündeki mim esreli"),
    ("لِلَّهِ", "İnce", "Allah'a aittir", "Önündeki lam esreli"),
    ("فِي ٱللَّهِ", "İnce", "Allah için, Allah uğrunda", "Önündeki ye esreli"),
]

# Okuma sayfaları: (sûre, [ayetler])
EY_SURELER = [
    ("Fâtiha", ["بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "ٱلْحَمْدُ لِلَّهِ رَبِّ ٱلْعَٰلَمِينَ", "ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "مَٰلِكِ يَوْمِ ٱلدِّينِ", "إِيَّاكَ نَعْبُدُ وَإِيَّاكَ نَسْتَعِينُ", "ٱهْدِنَا ٱلصِّرَٰطَ ٱلْمُسْتَقِيمَ", "صِرَٰطَ ٱلَّذِينَ أَنْعَمْتَ عَلَيْهِمْ غَيْرِ ٱلْمَغْضُوبِ عَلَيْهِمْ وَلَا ٱلضَّآلِّينَ"]),
    ("Kevser", ["إِنَّآ أَعْطَيْنَٰكَ ٱلْكَوْثَرَ", "فَصَلِّ لِرَبِّكَ وَٱنْحَرْ", "إِنَّ شَانِئَكَ هُوَ ٱلْأَبْتَرُ"]),
    ("Asr", ["وَٱلْعَصْرِ", "إِنَّ ٱلْإِنسَٰنَ لَفِى خُسْرٍ", "إِلَّا ٱلَّذِينَ ءَامَنُوا۟ وَعَمِلُوا۟ ٱلصَّٰلِحَٰتِ وَتَوَاصَوْا۟ بِٱلْحَقِّ وَتَوَاصَوْا۟ بِٱلصَّبْرِ"]),
    ("İhlâs", ["قُلْ هُوَ ٱللَّهُ أَحَدٌ", "ٱللَّهُ ٱلصَّمَدُ", "لَمْ يَلِدْ وَلَمْ يُولَدْ", "وَلَمْ يَكُن لَّهُۥ كُفُوًا أَحَدٌۢ"]),
]
_EY_AYETLER = [(ad, ar) for ad, l in EY_SURELER for ar in l]

_EY_HR = [("َ", "üstün", 0), ("ِ", "esre", 1), ("ُ", "ötre", 2)]
_EY_TN = [("ً", "en"), ("ٍ", "in"), ("ٌ", "un")]
_EY_MD = [("ا", "َ", "â", "e"), ("ي", "ِ", "î", "i"), ("و", "ُ", "û", "u")]
_EY_FORM = ["ayrı", "başta", "ortada", "sonda"]
_EY_INCE = [h for h in HARFLER if h[0] in "بتكلمن"]
_EY_INCE_MED = [h for h in HARFLER if h[0] in "بتسمنل"]


def _ey_soru(soru, dogru, yanlislar, ar, aciklama, rnd):
    yanlis = []
    for y in yanlislar:
        if y != dogru and y not in yanlis:
            yanlis.append(y)
    secenek = [dogru] + yanlis[:3]
    rnd.shuffle(secenek)
    return {"soru": soru, "ar": ar, "secenek": secenek, "dogru": dogru, "aciklama": aciklama}


def _ey_ad(h, havuz, rnd):
    f = rnd.randrange(4)
    diger = [x[1] for x in havuz if x[1] != h[1]]
    rnd.shuffle(diger)
    return _ey_soru(f"Bu harfin adı nedir? (yazılış: {_EY_FORM[f]})", h[1], diger, sekiller(h[0])[f], f"{h[0]} harfinin adı {h[1]}, sesi “{h[2]}”.", rnd)


def _ey_harf(h, havuz, rnd):
    diger = [x[0] for x in havuz if x[0] != h[0]]
    rnd.shuffle(diger)
    return _ey_soru(f"Hangisi {h[1]} harfidir?", h[0], diger, "", f"{h[1]} harfi: {h[0]}", rnd)


def _ey_hareke(rnd, i, havuz=None):
    havuz = havuz or [h for h in HARFLER if h[0] not in "اع"]
    h = rnd.choice(havuz)
    isaret, ad, idx = _EY_HR[i % 3]

    def oku(x):
        return x[2] + (("a", "ı", "u") if x[3] else ("e", "i", "u"))[idx]

    sesli = ("a", "ı", "u") if h[3] else ("e", "i", "u")
    yanlis = [h[2] + sesli[j] for j in range(3) if j != idx]
    yanlis.append(rnd.choice([oku(x) for x in havuz if oku(x) != oku(h) and oku(x) not in yanlis]))
    return _ey_soru("Bu nasıl okunur?", oku(h), yanlis, h[0] + isaret, f"{h[1]} harfi {ad} ile “{oku(h)}” okunur.", rnd)


def _ey_isaret(rnd):
    isaret, ad, _ = rnd.choice(_EY_HR)
    return _ey_soru("Harfteki bu işaretin adı nedir?", ad.capitalize(), [x[1].capitalize() for x in _EY_HR], rnd.choice("بتج") + isaret, f"Bu işaret {ad} işaretidir.", rnd)


def _ey_tenvin(rnd, i):
    h = rnd.choice(_EY_INCE)
    isaret, son = _EY_TN[i % 3]
    yanlis = [h[2] + x[1] for j, x in enumerate(_EY_TN) if j != i % 3] + [h[2] + "e"]
    return _ey_soru("Bu nasıl okunur?", h[2] + son, yanlis, h[0] + isaret, f"Tenvin kelime sonunda “{son}” sesi verir: {h[2]}{son}.", rnd)


def _ey_med(rnd, i):
    h = rnd.choice(_EY_INCE_MED)
    m = _EY_MD[i % 3]
    yanlis = [h[2] + x[2] for x in _EY_MD if x is not m] + [h[2] + m[3]]
    return _ey_soru("Bu nasıl okunur?", h[2] + m[2], yanlis, h[0] + m[1] + m[0], f"Uzatma harfi sesi uzatır: {h[2]}{m[2]}.", rnd)


def _ey_kelime(rnd, k, liste, soru="Bu kelime nasıl okunur?"):
    ayni = [x[1] for x in liste if x != k]
    baska = [x[1] for x in _EY_TUM if x not in liste]
    rnd.shuffle(ayni)
    rnd.shuffle(baska)
    return _ey_soru(soru, k[1], ayni + baska, k[0], f"{k[0]} = {k[1]} ({k[2]})", rnd)


_EY_HRK = set(chr(c) for c in range(0x064B, 0x0660)) | {"\u0670"}


def _ey_harfleri(ar: str) -> list:
    return [c for c in ar if c not in _EY_HRK]


def _ey_birlesme(rnd, k, liste):
    """Ayrı harfleri birleştirip kelimeyi bulma."""
    h = _ey_harfleri(k[0])
    dogru = "".join(h)
    yanlis = []
    for _ in range(12):
        p = h[:]
        rnd.shuffle(p)
        w = "".join(p)
        if w != dogru and w not in yanlis:
            yanlis.append(w)
        if len(yanlis) >= 2:
            break
    yanlis += ["".join(_ey_harfleri(x[0])) for x in rnd.sample(liste, 2) if x != k]
    return _ey_soru("Bu harfler birleşince hangi kelime olur?", dogru, yanlis, " + ".join(h), f"{' + '.join(h)} = {dogru} ({k[1]}, {k[2]})", rnd)


def _ey_baglanmaz(rnd):
    dogru_h = rnd.choice([h for h in HARFLER if h[0] in BAGLANMAZ])
    digerleri = rnd.sample([h for h in HARFLER if h[0] not in BAGLANMAZ], 3)
    f = lambda h: f"{h[0]} ({h[1]})"
    return _ey_soru("Hangi harf kendinden sonraki harfe bağlanmaz?", f(dogru_h), [f(h) for h in digerleri], "",
                    "ا د ذ ر ز و harfleri kendinden sonraki harfe bağlanmaz.", rnd)


def _ey_harf_say(rnd, k):
    n = len(_ey_harfleri(k[0]))
    return _ey_soru("Bu kelime kaç harften oluşur?", str(n), [str(x) for x in (2, 3, 4, 5) if x != n], k[0], f"{k[0]} = {' + '.join(_ey_harfleri(k[0]))} ({n} harf)", rnd)


def _ey_ifade_anlam(rnd, k, liste):
    diger = [x[2] for x in liste if x != k]
    rnd.shuffle(diger)
    return _ey_soru("Bu ifadenin anlamı nedir?", k[2], diger, k[0], f"{k[0]} = {k[1]} ({k[2]})", rnd)


def _ey_lafz(rnd, k):
    ar, tur, _, neden = k
    kucuk = "kalın" if tur == "Kalın" else "ince"
    yanlis = ["İnce" if tur == "Kalın" else "Kalın", "Hiç okunmaz", "Uzatılarak okunur"]
    return _ey_soru("Bu ifadedeki Allah lafzının lamı nasıl okunur?", tur, yanlis, ar, f"{neden}, bu yüzden lam {kucuk} okunur.", rnd)


def _ey_ayet(rnd, v):
    ad, ar = v
    ok = okunus_c(ar, 0, 0)
    diger = [okunus_c(x[1], 0, 0) for x in _EY_AYETLER if x[1] != ar]
    rnd.shuffle(diger)
    return _ey_soru("Bu ayet nasıl okunur?", ok, diger, ar, f"{ad} Sûresi: {ok}", rnd)


def _ey_statik(rnd, q):
    return _ey_soru(q[0], q[2], q[3], q[1], q[4], rnd)


def _ey_sorular(a, rnd):
    t = a["tip"]
    if t == "harf":
        s = a["grup"]
        G = _EY_G[s]
        E = [h for g in _EY_G[:s] for h in g]
        havuz = G + E
        qs = [_ey_ad(h, havuz, rnd) for h in G]
        qs.append(_ey_ad(rnd.choice(E or G), havuz, rnd))
        qs.append(_ey_harf(rnd.choice(G), havuz, rnd))
        hp = [h for h in havuz if h[0] not in "اع"]
        qs += [_ey_hareke(rnd, rnd.randrange(3), hp) for _ in range(2)]
        if s == 0:
            qs.append(_ey_isaret(rnd))
    elif t == "birlesme":
        L = EY_KELIME["birlesik"]
        qs = [_ey_birlesme(rnd, k, L) for k in rnd.sample(L, 3)]
        qs.append(_ey_baglanmaz(rnd))
        qs.append(_ey_baglanmaz(rnd))
        qs += [_ey_harf_say(rnd, k) for k in rnd.sample(L, 2)]
    elif t == "okuma_k":
        L = EY_KELIME["birlesik"]
        qs = [_ey_kelime(rnd, k, L) for k in rnd.sample(L, 5)]
        qs.append(_ey_birlesme(rnd, rnd.choice(L[:14]), L))
    elif t == "ifade":
        L = EY_KELIME["ifade"]
        qs = [_ey_kelime(rnd, k, L, "Bu ifade nasıl okunur?") for k in rnd.sample(L, 3)]
        qs += [_ey_ifade_anlam(rnd, k, L) for k in rnd.sample(L, 3)]
    elif t == "med":
        qs = [_ey_med(rnd, i) for i in range(3)]
        qs += [_ey_kelime(rnd, k, EY_KELIME["med"]) for k in rnd.sample(EY_KELIME["med"], 3)]
    elif t in ("cezm", "sedde"):
        qs = [_ey_statik(rnd, q) for q in (EY_CEZM_S if t == "cezm" else EY_SEDDE_S)]
        qs += [_ey_kelime(rnd, k, EY_KELIME[t]) for k in rnd.sample(EY_KELIME[t], 3)]
    elif t == "tenvin":
        qs = [_ey_tenvin(rnd, i) for i in range(3)]
        qs += [_ey_kelime(rnd, k, EY_KELIME["tenvin"]) for k in rnd.sample(EY_KELIME["tenvin"], 3)]
    elif t == "peygamber":
        qs = [_ey_kelime(rnd, k, EY_KELIME["peygamber"], "Bu peygamber ismi nasıl okunur?") for k in rnd.sample(EY_KELIME["peygamber"], 6)]
    elif t == "lafz":
        qs = [_ey_lafz(rnd, k) for k in EY_LAFZ]
    elif t == "sure":
        qs = [_ey_ayet(rnd, v) for v in rnd.sample(_EY_AYETLER, 6)]
    else:
        qs = [_ey_ad(rnd.choice(HARFLER), HARFLER, rnd)]
        qs.append(_ey_birlesme(rnd, rnd.choice(EY_KELIME["birlesik"]), EY_KELIME["birlesik"]))
        qs.append(_ey_hareke(rnd, rnd.randrange(3)))
        qs.append(_ey_med(rnd, rnd.randrange(3)))
        qs.append(_ey_statik(rnd, rnd.choice(EY_CEZM_S)))
        qs.append(_ey_statik(rnd, rnd.choice(EY_SEDDE_S)))
        qs.append(_ey_tenvin(rnd, rnd.randrange(3)))
        qs.append(_ey_kelime(rnd, rnd.choice(EY_KELIME["peygamber"]), EY_KELIME["peygamber"], "Bu peygamber ismi nasıl okunur?"))
        qs.append(_ey_lafz(rnd, rnd.choice(EY_LAFZ)))
        qs.append(_ey_ayet(rnd, rnd.choice(_EY_AYETLER)))
    rnd.shuffle(qs)
    return qs


def _ey_hece_satirlari(G):
    satirlar = []
    for h in G:
        harf, ad, ses, kalin = h[0], h[1], h[2], h[3]
        if harf == "ا":
            ar, ok = ["أَ", "إِ", "أُ"], ["e", "i", "u"]
        else:
            sesli = ("a", "ı", "u") if kalin else ("e", "i", "u")
            ar = [harf + m[0] for m in _EY_HR]
            ok = [ses + x for x in sesli]
        satirlar.append(f'<div class="eyh"><span class="ar eyh-a">{"&nbsp; ".join(ar)}</span><span><b>{ad}</b> · {" · ".join(ok)}</span></div>')
    st.markdown("".join(satirlar), unsafe_allow_html=True)


def _ey_kelime_listesi(liste, boyut=2.0):
    for ar, ok, an in liste:
        c1, c2 = st.columns([2, 3])
        with c1:
            arabic(ar, boyut, center=True)
        with c2:
            st.markdown(f"**{ok}** ({an})")


def _ey_ogren(a):
    t = a["tip"]
    if t == "harf":
        s = a["grup"]
        G = _EY_G[s]
        if s == 0:
            st.write("Kitaptaki gibi ilk grupta harflerle birlikte üç kısa harekeyi de öğreniyoruz. Hareke, harfin hangi sesle okunacağını gösterir.")
            for isaret, ad, ok, ac in HAREKELER[:3]:
                c1, c2 = st.columns([1, 4])
                with c1:
                    arabic("ب" + isaret, 2.4, center=True)
                with c2:
                    st.markdown(f"**{ad}** · okunuş: **{ok}**. {ac}")
            st.markdown("---")
        st.write("Harfler, kitaptaki gibi birbirine benzeyen şekillere göre gruplandı. Her kartta harfin adını, sesini ve ayrı, başta, ortada, sonda yazılışını gör. Harf kelimede bulunduğu yere göre şekil değiştirir.")
        n = 4 if len(G) == 4 else 3
        for i in range(0, len(G), n):
            cols = st.columns(n)
            for col, h in zip(cols, G[i:i + n]):
                with col:
                    _harf_karti(h)
        st.markdown("**Hece okuma:** her harfi üstün, esre ve ötre ile oku.")
        _ey_hece_satirlari(G)
        if any(h[3] for h in G):
            st.info("Kalın harflerde (خ ص ض ط ظ غ ق) üstün “a”, esre “ı” okunur: ص → sa, sı, su.")
        if any(h[0] in BAGLANMAZ for h in G):
            st.caption("ا د ذ ر ز و harfleri kendinden sonraki harfe bağlanmaz.")
    elif t == "birlesme":
        st.write("Arapça sağdan sola yazılır ve harfler kelime içinde birbirine bağlanır. Bağlanınca harfin şekli değişir: başta, ortada ve sonda farklı yazılır (harf kartlarında gördün). **ا د ذ ر ز و** harfleri kendinden sonraki harfe bağlanmaz.")
        st.markdown("**Ayrı harflerden kelime**")
        for ar, ok, an in EY_KELIME["birlesik"][:6]:
            c1, c2 = st.columns([2, 3])
            with c1:
                arabic(" ".join(_ey_harfleri(ar)), 1.6, center=True)
            with c2:
                arabic("".join(_ey_harfleri(ar)), 2.0, center=True)
            st.caption(f"{' + '.join(_ey_harfleri(ar))} → {ok} ({an})")
        st.info("Kelimeyi okurken sağdan başla: her harfi hareke ile birlikte oku, sonra hepsini birleştir (ke-te-be → ketebe).")
    elif t == "okuma_k":
        st.write("Birleşik yazılmış, harekeli kelimeleri oku. Önce harfleri ve harekelerini tek tek tanı, sonra heceleri birleştir. Bu kelimelerin hepsi üstün, esre ve ötre ile okunur.")
        _ey_kelime_listesi(EY_KELIME["birlesik"])
    elif t == "med":
        st.write("Elif, ye ve vav harfleri uygun hareke sonrası geldiğinde sesi uzatır: üstünden sonra elif (â), esreden sonra ye (î), ötreden sonra vav (û).")
        for harf, isaret, uzun, _ in _EY_MD:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic("ب" + isaret + harf, 2.4, center=True)
            with c2:
                st.markdown(f"**b{uzun}**")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["med"])
    elif t == "cezm":
        st.write("**Cezm** (ْ) harfin üstüne konur ve harfi sessiz okutur: ünlü sesi vermez, önceki harfe bağlanır.")
        for ar, ok, ac in [("أَبْ", "eb", "be cezmli, sadece “b”"), ("كُتْ", "kut", "te cezmli, sadece “t”")]:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic(ar, 2.2, center=True)
            with c2:
                st.markdown(f"**{ok}** ({ac})")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["cezm"])
    elif t == "sedde":
        st.write("**Şedde** (ّ) harfin üstüne konur ve harfi iki kez, vurgulu okutur. İlk harf önceki sese bağlanır, ikincisi hareke ile okunur.")
        for ar, ok, ac in [("بَّ", "bbe", "şeddeli harf iki kez"), ("رَبَّ", "rabbe", "ra + şeddeli be")]:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic(ar, 2.2, center=True)
            with c2:
                st.markdown(f"**{ok}** ({ac})")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["sedde"])
    elif t == "tenvin":
        st.write("**Tenvin**, kelimenin sonunda çift hareke olarak görünür ve sonuna “n” sesi ekler.")
        for isaret, son in _EY_TN:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic("ب" + isaret, 2.4, center=True)
            with c2:
                st.markdown(f"**b{son}**")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["tenvin"])
    elif t == "peygamber":
        st.write("Öğrendiklerini peygamber isimlerini okuyarak pekiştir.")
        _ey_kelime_listesi(EY_KELIME["peygamber"])
    elif t == "lafz":
        st.write("**Lafzatullah**, Allah lafzıdır. Lafzdaki lam, önündeki harfin harekesine göre okunur: önünde **üstün veya ötre** varsa **kalın**, **esre** varsa **ince** okunur.")
        for ar, tur, an, neden in EY_LAFZ:
            c1, c2, c3 = st.columns([3, 1, 3])
            with c1:
                arabic(ar, 1.8, center=True)
            with c2:
                st.markdown(f"**{tur}**")
            with c3:
                st.caption(f"{an}. {neden}.")
    elif t == "ifade":
        st.write("Günlük hayatta ve ibadette en çok okunan dua ve zikir ifadelerini oku. Öğrendiğin cezm, şedde, med ve Lafzatullah kurallarını burada birlikte kullanıyorsun.")
        _ey_kelime_listesi(EY_KELIME["ifade"], 1.7)
    elif t == "sure":
        st.write("Öğrendiklerinle kısa sûreleri oku. Okunuşlar yaklaşık gösterimdir. Doğru telaffuzu Kur'an Cüzler bölümünde imamların sesinden dinleyebilirsin.")
        for i, (ad, ayetler) in enumerate(EY_SURELER):
            with st.expander(f"{ad} Sûresi ({len(ayetler)} ayet)", expanded=i == 0):
                for n, ar in enumerate(ayetler, 1):
                    arabic(ar, 1.9)
                    st.markdown(f"*{n}.* {okunus_c(ar, 0, 0)}")
    else:
        st.write("Son aşama! Harfler, harflerin birleşmesi, harekeler, cezm, şedde, tenvin, peygamber isimleri, Lafzatullah ve sûre ayetlerinden karışık 10 soru gelecek. En az 9'unu bilmen gerekiyor.")


def _ey_prog() -> dict:
    """Aşama ilerlemesi. Eski 15 aşamalı kayıt varsa yeni sıraya taşır."""
    d = get_prog(EY_KEY, None)
    if d is None:
        eski = get_prog("elifba_kitap", None)
        d = {"tamam": []}
        if eski:
            harita = {i: i for i in range(7)}
            harita.update({7: 9, 8: 10, 9: 11, 10: 12, 11: 13, 12: 14, 13: 16, 14: 17})
            d["tamam"] = sorted({harita[i] for i in eski.get("tamam", []) if i in harita})
            set_prog(EY_KEY, d)
    return d


def _ey_tamamla(asama_id):
    ss = st.session_state
    d = _ey_prog()
    t = set(d.get("tamam", []))
    t.add(asama_id)
    d["tamam"] = sorted(t)
    set_prog(EY_KEY, d)
    ss["ey_sec"] = min(asama_id + 1, len(EY_ASAMALAR) - 1)
    ss["ey_quiz"] = None
    ss["eb_poz"] = ss.get("eb_poz", 0) + 1


def _ey_yeniden():
    st.session_state["ey_quiz"] = None


def _ey_sifirla():
    set_prog(EY_KEY, {"tamam": []})
    st.session_state["eb_poz"] = 0
    st.session_state["ey_sec"] = 0
    st.session_state["ey_quiz"] = None


def _ey_quiz(a, tamam):
    ss = st.session_state
    q = ss.get("ey_quiz")
    if not q or q["asama"] != a["id"]:
        ss["ey_n"] = ss.get("ey_n", 0) + 1
        q = {"asama": a["id"], "qs": _ey_sorular(a, random.Random()), "i": 0, "dogru": 0, "kontrol": False, "sonuc": None, "n": ss["ey_n"]}
        ss["ey_quiz"] = q
    toplam = len(q["qs"])
    gecme = toplam - 1
    if q["i"] >= toplam:
        if q["dogru"] >= gecme:
            st.success(f"Tebrikler! {toplam} sorudan {q['dogru']} tanesini bildin.")
            if a["id"] not in tamam:
                st.button("Aşamayı tamamla ve devam et ▶", type="primary", on_click=_ey_tamamla, args=(a["id"],), key=f"ey_ok_{q['n']}")
            elif a["id"] < len(EY_ASAMALAR) - 1:
                st.button("Sonraki aşamaya geç ▶", on_click=lambda i=a["id"]: ss.update(ey_sec=i + 1, ey_quiz=None, eb_poz=ss.get("eb_poz", 0) + 1), key=f"ey_nx_{q['n']}")
        else:
            st.warning(f"{toplam} sorudan {q['dogru']} tanesini bildin. Geçmek için en az {gecme} doğru gerekiyor. Konuyu tekrar okuyup yeniden dene.")
            st.button("Tekrar dene", on_click=_ey_yeniden, key=f"ey_tr_{q['n']}")
        return
    st.progress(q["i"] / toplam, text=f"Soru {q['i'] + 1}/{toplam} · geçmek için {gecme} doğru")
    s = q["qs"][q["i"]]
    st.markdown(f"**{s['soru']}**")
    if s["ar"]:
        arabic(s["ar"], 3.2, center=True)
    secim = st.radio("Cevap", s["secenek"], index=None, key=f"eyr_{q['n']}_{q['i']}", label_visibility="collapsed")
    if not q["kontrol"]:
        if st.button("Kontrol et", disabled=secim is None, key=f"eyk_{q['n']}_{q['i']}"):
            q["kontrol"] = True
            q["sonuc"] = secim == s["dogru"]
            q["dogru"] += int(q["sonuc"])
            st.rerun()
    else:
        if q["sonuc"]:
            st.success(f"Doğru! {s['aciklama']}")
        else:
            st.error(f"Yanlış. Doğru cevap: {s['dogru']}. {s['aciklama']}")
        if st.button("Sonraki ▶", key=f"eys_{q['n']}_{q['i']}"):
            q["i"] += 1
            q["kontrol"] = False
            st.rerun()


def _ey_serit(tamam, sec):
    dugumler = []
    for a in EY_ASAMALAR:
        i = a["id"]
        acik = i == 0 or (i - 1) in tamam
        sinif = "done" if i in tamam else ("open" if acik else "lock")
        if i == sec:
            sinif += " sel"
        ic = "✓" if i in tamam else (str(i + 1) if acik else "🔒")
        dugumler.append(f'<div class="eyn {sinif}" title="{a["ad"]}">{ic}</div>')
    st.markdown('<div class="eys">' + "".join(dugumler) + "</div>", unsafe_allow_html=True)


def _elifba_yolu():
    ss = st.session_state
    tamam = set(_ey_prog().get("tamam", []))
    ilk = next((a["id"] for a in EY_ASAMALAR if a["id"] not in tamam), EY_ASAMALAR[-1]["id"])
    ss.setdefault("ey_sec", ilk)
    acik = [a for a in EY_ASAMALAR if a["id"] == 0 or (a["id"] - 1) in tamam]
    ids = [a["id"] for a in acik]
    if ss["ey_sec"] not in ids:
        ss["ey_sec"] = ilk

    st.progress(len(tamam) / len(EY_ASAMALAR), text=f"{len(tamam)}/{len(EY_ASAMALAR)} aşama tamamlandı")
    _ey_serit(tamam, ss["ey_sec"])

    def etiket(a):
        on = " ".join(h[0] for h in _EY_G[a["grup"]]) if a["tip"] == "harf" else ""
        return f"{'✓' if a['id'] in tamam else '▶'} {a['id'] + 1}. {a['ad']}" + (f"  ({on})" if on else "")

    etiketler = [etiket(a) for a in acik]
    secim = st.selectbox("Aşama", etiketler, index=ids.index(ss["ey_sec"]), key=f"ey_box_{ss['ey_sec']}")
    yeni = ids[etiketler.index(secim)]
    if yeni != ss["ey_sec"]:
        ss["ey_sec"] = yeni
        ss["ey_quiz"] = None
        st.rerun()

    a = EY_ASAMALAR[ss["ey_sec"]]
    st.subheader(f"{a['id'] + 1}. aşama: {a['ad']}")
    with st.container(border=True):
        _ey_ogren(a)
    st.markdown("#### Alıştırma")
    _ey_quiz(a, tamam)

    if len(tamam) == len(EY_ASAMALAR):
        st.balloons()
        st.success("Elifba'yı bitirdin, Allah kabul etsin! Şimdi Kur'an Cüzler bölümünde ayetleri okuyabilirsin.")
        st.button("Kur'an Cüzler'e geç ▶", type="primary", on_click=_git, args=("cuzler",), key="ey_cuz")
    if tamam:
        with st.expander("İlerlemeyi sıfırla"):
            st.button("Elifba yolunu baştan başlat", on_click=_ey_sifirla, key="ey_sifirla")


EB_ATLA = set(range(7))  # harf grupları alıştırması akıştan çıkarıldı, harfler kitabın ilk sayfasında
EB_ASAMALAR = [a for a in EY_ASAMALAR if a["id"] not in EB_ATLA]


def _eb_sayi(tamam):
    return len([a for a in EB_ASAMALAR if a["id"] in tamam])


# Elifba akışı: kitap sayfaları ve alıştırma aşamaları tek sırada ilerler.
# ("k", n) = kitap sayfası n, ("a", n) = n. aşamanın anlatımı ve alıştırması
EB_SIRA = [("k", i) for i in range(25)]  # yalnız kitap sayfaları, kitabın sırasıyla


def _ongun_git(asama: int):
    st.session_state["ey_sec"] = asama
    st.session_state["ey_quiz"] = None
    st.session_state["eb_poz"] = 0
    _git("elifba")


def _eb_git(fark: int):
    ss = st.session_state
    ss["eb_poz"] = min(max(ss.get("eb_poz", 0) + fark, 0), len(EB_SIRA) - 1)


def _eb_gezgin(sayfalar, poz, anahtar):
    n = len(EB_SIRA)
    tur, i = EB_SIRA[poz]
    baslik = sayfalar[i][0]
    c1, c2, c3 = st.columns([1, 2, 1])
    c1.button("← Önceki", key=f"eb_onc_{anahtar}", on_click=_eb_git, args=(-1,), disabled=poz == 0, use_container_width=True)
    c2.markdown(f"<div style='text-align:center;padding-top:.4rem'><b>Sayfa {poz + 1} / {n}</b><br><small>{baslik}</small></div>", unsafe_allow_html=True)
    c3.button("Sonraki →", key=f"eb_snr_{anahtar}", on_click=_eb_git, args=(1,), disabled=poz == n - 1, use_container_width=True)


def render_elifba():
    st.title("🔤 Elifba")
    ss = st.session_state
    sayfalar = kitap_sayfalari()
    n = len(EB_SIRA)
    ss["eb_poz"] = min(max(ss.get("eb_poz", 0), 0), n - 1)
    poz = ss["eb_poz"]
    st.progress((poz + 1) / n, text=f"Sayfa {poz + 1} / {n}")
    _eb_gezgin(sayfalar, poz, "ust")
    st.markdown(sayfalar[EB_SIRA[poz][1]][1], unsafe_allow_html=True)
    _eb_gezgin(sayfalar, poz, "alt")
    if poz == n - 1:
        st.success("Elifba'yı bitirdin, Allah kabul etsin! Şimdi Kur'an Cüzler bölümünde ayetleri okuyabilirsin.")
        st.button("Kur'an Cüzler'e geç ▶", type="primary", on_click=_git, args=("cuzler",), key="ey_cuz")


# ======================================================================
# modules/cuzler.py
# ======================================================================
def _cuz_detay(no):
    okunan = set(get_prog("hatim", []))

    st.write("30 cüzü okuyabilir; her ayetin Türkçe okunuşunu, Diyanet mealini görebilir ve Mescid-i Haram imamlarından birinin sesiyle dinleyebilirsiniz.")
    _, ad, sure_no, ayet_no = CUZLER[no - 1]

    c1, c2 = st.columns([3, 1])
    c1.info(f"{no}. cüz **{ad} Sûresi, {ayet_no}. ayet** ile başlar.")
    isaretli = c2.checkbox("Okudum", value=no in okunan, key=f"cuz_okudum_{no}")
    if isaretli and no not in okunan:
        okunan.add(no)
        set_prog("hatim", sorted(okunan))
    elif not isaretli and no in okunan:
        okunan.discard(no)
        set_prog("hatim", sorted(okunan))

    kari = kari_sec()
    k = _kuran_metni()
    bas = (CUZLER[no - 1][2], CUZLER[no - 1][3])
    bit = (CUZLER[no][2], CUZLER[no][3]) if no < 30 else (115, 1)
    ar, ses, g = [], [], 0
    for sn in range(1, 115):
        for an, metin in enumerate(k["ay"][sn - 1], 1):
            g += 1
            if (sn, an) < bas or (sn, an) >= bit:
                continue
            tam = metin
            ar.append({"text": tam, "numberInSurah": an, "surah": {"number": sn, "englishName": k["tr"][sn - 1]}})
            ses.append({"audio": f"https://cdn.islamic.network/quran/audio/{_KARI_BITRATE.get(kari, 128)}/{kari}/{g}.mp3"})
    meal = {}
    try:
        for x in api_get(f"/juz/{no}/tr.diyanet")["data"]["ayahs"]:
            meal[(x["surah"]["number"], x["numberInSurah"])] = x["text"]
    except Exception:
        st.caption("Meal şu an alınamadı (meal için internet gerekir). Arapça, okunuş ve ses açık.")
    tr = [{"text": meal.get((a["surah"]["number"], a["numberInSurah"]), "")} for a in ar]

    ayet_listesi(ar, tr, ses, sayfa_boyutu=10, key=f"cuz{no}", hepsi_acik=True)


_AR_RAKAM = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _cuz_sec(no, sf=0):
    ss = st.session_state
    no = min(max(no, 1), 30)
    ss["cuz_sec"] = f"{no}. Cüz — {CUZLER[no - 1][1]}"
    ss["cuz_sf"] = sf
    set_prog("cuz_son", no)


def _cuz_sf(d, sf_say):
    ss = st.session_state
    ss["cuz_sf"] = min(max(ss.get("cuz_sf", 0) + d, 0), sf_say - 1)


@st.cache_resource(show_spinner=False)
def _kuran_metni():
    """docs/kuran.json (v2: sûre türleri 'tp' dahil)."""
    return json.loads((Path(__file__).parent / "docs" / "kuran.json").read_text(encoding="utf-8"))


@st.cache_data(show_spinner=False)
def _cuz_sayfalari(no: int):
    """Cüzün ayetlerini, yaklaşık bir mushaf sayfası uzunluğunda parçalara böler (internet gerekmez)."""
    k = _kuran_metni()
    bas = (CUZLER[no - 1][2], CUZLER[no - 1][3])
    bit = (CUZLER[no][2], CUZLER[no][3]) if no < 30 else (115, 1)
    sayfalar, sf, uz = [], [], 0
    for sn in range(1, 115):
        for an, metin in enumerate(k["ay"][sn - 1], 1):
            if (sn, an) < bas or (sn, an) >= bit:
                continue
            if an == 1 and sf and uz > 250:
                sayfalar.append(sf)
                sf, uz = [], 0
            sf.append((sn, an, metin))
            uz += len(metin)
            if uz >= 650:
                sayfalar.append(sf)
                sf, uz = [], 0
    if sf:
        sayfalar.append(sf)
    return sayfalar


def _cuz_oku(no):
    ss = st.session_state
    k = _kuran_metni()
    sayfalar = _cuz_sayfalari(no)
    n = len(sayfalar)
    ss["cuz_sf"] = min(max(ss.get("cuz_sf", 0), 0), n - 1)
    sf = ss["cuz_sf"]
    il = dict(get_prog("hatim_ilerleme", {}))
    if sf + 1 > int(il.get(str(no), 0)):
        il[str(no)] = sf + 1
        set_prog("hatim_ilerleme", il)
    boyut = st.session_state.get("cuz_boy", 2.2)
    okunus_ac = st.session_state.get("cuz_ok", False)

    def gezgin(kk):
        c1, c2, c3 = st.columns([1, 2, 1])
        c1.button("◀ Önceki", key=f"cz_onc_{kk}", on_click=_cuz_sf, args=(-1, n), disabled=sf == 0, use_container_width=True)
        c2.markdown(f"<div style='text-align:center;padding-top:.4rem'><b>Sayfa {sf + 1} / {n}</b></div>", unsafe_allow_html=True)
        c3.button("Sonraki ▶", key=f"cz_snr_{kk}", on_click=_cuz_sf, args=(1, n), disabled=sf == n - 1, use_container_width=True)

    gezgin("ust")
    parcalar, ok_parca = [], []
    for sn, an, metin in sayfalar[sf]:
        if an == 1:
            parcalar.append(f'<div class="cz-sure">{k["ad"][sn - 1]} · <small>{k["tr"][sn - 1]}</small></div>')
            if sn not in (1, 9):
                parcalar.append(f'<div class="cz-bes">{BESMELE}</div>')
        goster = strip_bismillah(metin, sn, an)
        parcalar.append(f'{goster} <span class="cz-no">﴿{str(an).translate(_AR_RAKAM)}﴾</span> ')
        if okunus_ac:
            ok_parca.append(f"{okunus_c(metin, sn, an)} <sup>({an})</sup>")
    st.markdown(f'<div class="ar cz-metin" style="font-size:{boyut}rem">{"".join(parcalar)}</div>', unsafe_allow_html=True)
    if okunus_ac:
        st.caption(OKUNUS_NOT)
        st.markdown("<div style='line-height:1.9;font-size:1.05rem'><i>" + " ".join(ok_parca) + "</i></div>", unsafe_allow_html=True)
    gezgin("alt")
    if sf == n - 1:
        okunan = set(get_prog("hatim", []))
        if st.checkbox("Bu cüzü okudum", value=no in okunan, key=f"cuz_okudum_{no}"):
            if no not in okunan:
                okunan.add(no)
                set_prog("hatim", sorted(okunan))
        elif no in okunan:
            okunan.discard(no)
            set_prog("hatim", sorted(okunan))
        if no < 30:
            st.button(f"{no + 1}. cüze geç ▶", key="cz_sonraki_cuz", type="primary", on_click=_cuz_sec, args=(no + 1,), use_container_width=True)


def render_cuzler():
    st.title("📖 Kur'an-ı Kerîm")
    ss = st.session_state
    secenekler = [f"{n}. Cüz — {ad}" for n, ad, _, _ in CUZLER]
    if "cuz_sec" not in ss:
        son = get_prog("cuz_son", 1)
        ss["cuz_sec"] = secenekler[min(max(int(son) if str(son).isdigit() else 1, 1), 30) - 1]
        ss["cuz_sf"] = 0
    secim = st.selectbox("Cüz seçin", secenekler, key="cuz_sec", on_change=lambda: ss.update(cuz_sf=0))
    no = secenekler.index(secim) + 1
    _, ad, sure_no, ayet_no = CUZLER[no - 1]
    mod = st.radio("Görünüm", ["📖 Oku", "🎧 Ses, okunuş ve meal"], horizontal=True, key="cuz_mod", label_visibility="collapsed")
    if mod.startswith("📖"):
        with st.expander("Yazı ayarları"):
            st.select_slider("Yazı boyutu", options=[1.6, 1.9, 2.2, 2.6, 3.0], value=2.2, key="cuz_boy")
            st.checkbox("Okunuşu altta göster", key="cuz_ok")
            st.caption("Kur'an metni uygulamanın içindedir, internet gerekmez. Ses, okunuş ve meal için internet gerekir. Metin: Tanzil Projesi (tanzil.net), CC BY 3.0.")
        _cuz_oku(no)
    else:
        _cuz_detay(no)


# ======================================================================
# modules/namaz.py
# ======================================================================
ILLER = [
    "Adana", "Adıyaman", "Afyonkarahisar", "Ağrı", "Aksaray", "Amasya", "Ankara", "Antalya", "Ardahan", "Artvin",
    "Aydın", "Balıkesir", "Bartın", "Batman", "Bayburt", "Bilecik", "Bingöl", "Bitlis", "Bolu", "Burdur", "Bursa",
    "Çanakkale", "Çankırı", "Çorum", "Denizli", "Diyarbakır", "Düzce", "Edirne", "Elazığ", "Erzincan", "Erzurum",
    "Eskişehir", "Gaziantep", "Giresun", "Gümüşhane", "Hakkâri", "Hatay", "Iğdır", "Isparta", "İstanbul", "İzmir",
    "Kahramanmaraş", "Karabük", "Karaman", "Kars", "Kastamonu", "Kayseri", "Kilis", "Kırıkkale", "Kırklareli",
    "Kırşehir", "Kocaeli", "Konya", "Kütahya", "Malatya", "Manisa", "Mardin", "Mersin", "Muğla", "Muş", "Nevşehir",
    "Niğde", "Ordu", "Osmaniye", "Rize", "Sakarya", "Samsun", "Şanlıurfa", "Siirt", "Sinop", "Sivas", "Şırnak",
    "Tekirdağ", "Tokat", "Trabzon", "Tunceli", "Uşak", "Van", "Yalova", "Yozgat", "Zonguldak",
]

VAKITLER = [("Fajr", "İmsak"), ("Sunrise", "Güneş"), ("Dhuhr", "Öğle"), ("Asr", "İkindi"), ("Maghrib", "Akşam"), ("Isha", "Yatsı")]

# aladhan API için şehir adlarının Latin harfli karşılığı
_TR = str.maketrans("ÇĞİÖŞÜçğıöşüÂâÎîÛû", "CGIOSUcgiosuAaIiUu")


def _latin(s: str) -> str:
    return s.translate(_TR)


def _vakitler(sehir: str, ulke: str):
    return get_json(
        "https://api.aladhan.com/v1/timingsByCity",
        (("city", _latin(sehir)), ("country", ulke), ("method", "13")),
    )["data"]


def render_namaz():
    st.title("🕌 Namaz Vakitleri")
    st.caption("Vakitler Aladhan servisinden, Diyanet hesaplama yöntemiyle alınır. Resmî vakitler için Diyanet'i esas alın.")

    c1, c2 = st.columns([1, 2])
    mod = c1.radio("Konum", ["Türkiye", "Diğer"], horizontal=True)
    if mod == "Türkiye":
        sehir = c2.selectbox("İl", ILLER, index=ILLER.index(get_prog("sehir", "İstanbul")))
        ulke = "Turkey"
    else:
        sehir = c2.text_input("Şehir (Latin harflerle)", "Mecca")
        ulke = st.text_input("Ülke (İngilizce)", "Saudi Arabia")
    if mod == "Türkiye" and sehir != get_prog("sehir"):
        set_prog("sehir", sehir)

    try:
        veri = _vakitler(sehir, ulke)
    except Exception:
        st.error("Vakitler alınamadı. Şehir adını kontrol edin veya internet bağlantınızı yenileyin.")
        return

    t = veri["timings"]
    tz = ZoneInfo(veri["meta"]["timezone"])
    simdi = datetime.now(tz)
    miladi = veri["date"]["gregorian"]["date"]
    hicri = veri["date"]["hijri"]
    st.subheader(f"{sehir} · {miladi}")
    st.caption(f"Hicrî: {hicri['day']} {hicri['month']['en']} {hicri['year']}")

    zamanlar = []
    for anahtar, ad in VAKITLER:
        s, d = (int(x) for x in t[anahtar].split(" ")[0].split(":"))
        zamanlar.append((ad, simdi.replace(hour=s, minute=d, second=0, microsecond=0)))

    siradaki = next(((ad, z) for ad, z in zamanlar if z > simdi), None)
    if siradaki is None:
        siradaki = (zamanlar[0][0], zamanlar[0][1] + timedelta(days=1))
    kalan = siradaki[1] - simdi
    saat, dk = divmod(int(kalan.total_seconds()) // 60, 60)
    st.success(f"Sıradaki vakit: **{siradaki[0]}** ({siradaki[1].strftime('%H:%M')}) · {saat} saat {dk} dakika kaldı")

    cols = st.columns(6)
    for col, (ad, z) in zip(cols, zamanlar):
        with col, st.container(border=True):
            st.markdown(f"<div style='text-align:center'>{ad}<br><b style='font-size:1.4rem'>{z.strftime('%H:%M')}</b></div>", unsafe_allow_html=True)


# ======================================================================
# modules/esma.py
# ======================================================================
def _esma_ac():
    st.session_state["esma_acik"] = not st.session_state.get("esma_acik", False)


def _esma_git(d):
    ss = st.session_state
    ss["esma_kart"] = (ss.get("esma_kart", 0) + d) % len(ESMA)
    ss["esma_acik"] = False


def render_esma():
    st.title("✨ Esmâ-ül Hüsnâ")
    st.write("Allah'ın 99 güzel ismini öğrenin, ezberleyin ve kendinizi test edin.")
    ezber = set(get_prog("esma_ezber", []))
    st.progress(len(ezber) / len(ESMA), text=f"Ezberlenen: {len(ezber)}/{len(ESMA)}")

    t1, t2, t3 = st.tabs(["Tümü", "Kartlarla çalış", "Test"])

    with t1:
        ara = st.text_input("Ara (okunuş veya anlam)")
        onceki = set(ezber)
        liste = [(i, ar, ok, an) for i, (ar, ok, an) in enumerate(ESMA, 1) if not ara or ara.lower() in (ok + an).lower()]
        for r in range(0, len(liste), 2):
            with st.container(key=f"esrow_{r}"):
                kolonlar = st.columns(2)
                for kol, (i, ar, ok, an) in zip(kolonlar, liste[r:r + 2]):
                    with kol:
                        with st.container(key=f"esk_{i}"):
                            durum = " es-ok" if i in onceki else ""
                            st.markdown(
                                f'<div class="es-kart{durum}"><span class="es-no">{i}</span>'
                                f'<div class="ar es-ar">{ar}</div><div class="es-ok-ad">{ok}</div><div class="es-an">{an}</div></div>',
                                unsafe_allow_html=True)
                            if st.checkbox("Ezberledim", value=i in ezber, key=f"esma_e_{i}"):
                                ezber.add(i)
                            else:
                                ezber.discard(i)
        if ezber != set(get_prog("esma_ezber", [])):
            set_prog("esma_ezber", sorted(ezber))

    with t2:
        ss = st.session_state
        ss.setdefault("esma_kart", 0)
        ss.setdefault("esma_acik", False)
        ar, ok, an = ESMA[ss.esma_kart]
        ic = (f'<div class="esk-ok">{ok}</div><div class="esk-an">{an}</div>' if ss.esma_acik else '<div class="esk-ip">👆</div>')
        with st.container(key="kart_esk"):
            st.markdown(f'<div class="esk-k"><div class="esk-no">{ss.esma_kart + 1} / {len(ESMA)}</div><div class="ar esk-ar">{ar}</div>{ic}</div>', unsafe_allow_html=True)
            st.button("Aç / kapat", key="git_esk", on_click=_esma_ac)
        c1, c2 = st.columns(2)
        c1.button("◀ Önceki", key="esn_onc", on_click=_esma_git, args=(-1,), use_container_width=True)
        c2.button("Sonraki ▶", key="esn_snr", on_click=_esma_git, args=(1,), use_container_width=True)

    with t3:
        ss = st.session_state
        if "esma_q" not in ss:
            ss.esma_q = random.randrange(len(ESMA))
            ss.esma_n = 0
            ss.esma_kontrol = False
            ss.esma_dogru = 0
            ss.esma_toplam = 0
        dogru = ESMA[ss.esma_q]
        rnd = random.Random(ss.esma_q * 1000 + ss.esma_n)
        yanlis = rnd.sample([e for e in ESMA if e is not dogru], 3)
        secenek = [e[1] for e in yanlis] + [dogru[1]]
        rnd.shuffle(secenek)
        st.metric("Skor", f"{ss.esma_dogru}/{ss.esma_toplam}")
        arabic(dogru[0], 3.5, center=True)
        secim = st.radio("Okunuşu hangisi?", secenek, index=None, key=f"esma_r_{ss.esma_q}_{ss.esma_n}")
        if not ss.esma_kontrol:
            if st.button("Kontrol et", disabled=secim is None, key="esma_kontrol_btn"):
                ss.esma_kontrol = True
                ss.esma_toplam += 1
                ss.esma_sonuc = secim == dogru[1]
                ss.esma_dogru += int(ss.esma_sonuc)
                st.rerun()
        else:
            if ss.esma_sonuc:
                st.success(f"Doğru! {dogru[1]}: {dogru[2]}")
            else:
                st.error(f"Yanlış. Doğrusu {dogru[1]}: {dogru[2]}")
            if st.button("Sonraki soru", key="esma_sonraki"):
                ss.esma_q = random.randrange(len(ESMA))
                ss.esma_n += 1
                ss.esma_kontrol = False
                st.rerun()


# ======================================================================
# modules/zikir.py
# ======================================================================
def _sayaclar() -> dict:
    return get_prog("zikir", {})


def _zikir_kat(ad: str, tercih: str = ""):
    """Zikrin temasını verir. tercih (örn. '🤲 Mağfiret') seçiliyse ve zikir o temadaysa o tema kullanılır."""
    if tercih and not tercih.startswith("Tümü"):
        for k_ad, simge, renk, adlar in ZIKIR_TEMALARI:
            if tercih.startswith(f"{simge} {k_ad} ·") and ad in adlar:
                return k_ad, simge, renk
    for k_ad, simge, renk, adlar in ZIKIR_TEMALARI:
        if ad in adlar:
            return k_ad, simge, renk
    return "Diğer", "📿", "#1b7f5a"


def _zikir_ac(i):
    st.session_state["zk_sec"] = i


def _zikir_liste():
    st.session_state.pop("zk_sec", None)


def _zikir_halka(sayi: int, hedef: int, renk: str) -> str:
    oran = min(sayi / hedef, 1.0) if hedef else 0
    c = 2 * 3.14159 * 52
    kalan = max(hedef - sayi, 0)
    return (
        f'<div style="display:grid;place-items:center;margin:2px 0 6px"><svg viewBox="0 0 120 120" style="width:min(168px,48vw);height:auto;filter:drop-shadow(0 6px 14px {renk}33)">'
        f'<defs><linearGradient id="zg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{renk}"/><stop offset="1" stop-color="{renk}" stop-opacity=".55"/></linearGradient></defs>'
        f'<circle cx="60" cy="60" r="52" fill="{renk}12" stroke="rgba(128,128,128,.18)" stroke-width="5"/>'
        f'<circle cx="60" cy="60" r="52" fill="none" stroke="url(#zg)" stroke-width="5" stroke-linecap="round" '
        f'stroke-dasharray="{c:.1f}" stroke-dashoffset="{c * (1 - oran):.1f}" transform="rotate(-90 60 60)"/>'
        f'<text x="60" y="68" text-anchor="middle" font-size="34" font-weight="800" fill="currentColor" font-family="system-ui,sans-serif">{sayi}</text>'
        f'<text x="60" y="86" text-anchor="middle" font-size="8.5" fill="gray" font-family="system-ui,sans-serif">hedef {hedef} · kalan {kalan}</text></svg></div>'
    )


@st.fragment
def _zikir_sayac(sec: int, renk: str):
    """Sayaç bölümü: dokunuşlarda yalnızca bu parça yeniden çalışır, bu yüzden hızlıdır."""
    ad, ar, ok, an, hedef0 = ZIKIRLER[sec]
    gun = today()
    veri = _sayaclar()
    bugun = veri.get(gun, {})
    hedefler = get_prog("zikir_hedef", {})
    hedef = int(hedefler.get(ad, hedef0))

    def hedef_sec(v):
        hedefler[ad] = v
        set_prog("zikir_hedef", hedefler)

    st.caption("Hedef seç")
    hc = st.columns(3)
    for col, v in zip(hc, (33, 41, 100)):
        col.button(str(v), key=f"zh_{v}", on_click=hedef_sec, args=(v,), use_container_width=True, type="primary" if hedef == v else "secondary")
    if hedef not in (33, 41, 100):
        st.caption(f"Bu zikrin varsayılan hedefi {hedef}.")
    sayi = bugun.get(ad, 0)
    def degis(delta):
        bugun[ad] = max(0, sayi + delta)
        veri[gun] = bugun
        set_prog("zikir", veri)

    with st.container(key="zk_halka"):
        st.markdown(_zikir_halka(sayi, hedef, renk), unsafe_allow_html=True)
        st.button("Say", key="zk_art", on_click=degis, args=(1,))
    st.caption("Saymak için daireye dokunun")
    if sayi >= hedef:
        st.success("Hedefe ulaştınız, Allah kabul etsin! 🤲")
    st.button("↶ Geri al", key="zk_geri_al", on_click=degis, args=(-1,), disabled=sayi == 0, use_container_width=True)


def render_zikir():
    st.title("📿 Günlük Zikir")
    gun = today()
    veri = _sayaclar()
    bugun = veri.get(gun, {})
    sec = st.session_state.get("zk_sec")

    if sec is None:
        st.caption("Bir zikir seçin. Sayaç her gün sıfırdan başlar, dünkü sayılarınız geçmişte saklanır.")
        toplam = sum(bugun.values())
        st.markdown(
            f'<div class="eys"><b>{toplam}</b> zikir bugün · <b>{sum(1 for v in bugun.values() if v)}</b> farklı zikir</div>',
            unsafe_allow_html=True,
        )
        hedefler_l = get_prog("zikir_hedef", {})
        kats = [f"Tümü · {len(ZIKIRLER)}"] + [f"{k[1]} {k[0]} · {len(k[3])}" for k in ZIKIR_TEMALARI]
        ss0 = st.session_state
        if "zk_kat" not in ss0:  # sayaçtan dönünce seçilen tema korunur
            ss0["zk_kat"] = ss0.get("zk_kat_s", kats[0]) if ss0.get("zk_kat_s") in kats else kats[0]
        if "zk_ara" not in ss0:
            ss0["zk_ara"] = ss0.get("zk_ara_s", "")
        kat = st.radio("Tema", kats, key="zk_kat", horizontal=True, label_visibility="collapsed") or kats[0]
        q = st.text_input("Ara", key="zk_ara", placeholder="🔍 Zikir ara", label_visibility="collapsed") or ""
        ss0["zk_kat_s"] = kat
        ss0["zk_ara_s"] = q
        q = q.strip().lower()
        idx = []
        for i, (ad, ar, ok, an, hedef) in enumerate(ZIKIRLER):
            if not kat.startswith("Tümü") and not any(kat.startswith(f"{t[1]} {t[0]} ·") and ad in t[3] for t in ZIKIR_TEMALARI):
                continue
            if q and q not in (ad + " " + ok + " " + an).lower():
                continue
            idx.append(i)
        if not idx:
            st.info("Eşleşen zikir yok.")
        css = "".join(f".st-key-kart_zk{i}{{--c:{_zikir_kat(ZIKIRLER[i][0], kat)[2]}}}" for i in idx)
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
        for j in range(0, len(idx), 2):
            cols = st.columns(2)
            for col, i in zip(cols, idx[j:j + 2]):
                ad, ar, ok, an, hedef = ZIKIRLER[i]
                hedef = int(hedefler_l.get(ad, hedef))
                n = bugun.get(ad, 0)
                durum = f"✓ {n}/{hedef}" if n >= hedef else (f"{n}/{hedef}" if n else f"hedef {hedef}")
                yuzde = min(100, int(100 * n / hedef)) if hedef else 0
                with col, st.container(key=f"kart_zk{i}"):
                    st.markdown(
                        f'<div class="kz{" kz-ok" if n >= hedef else ""}"><div class="kz-ic">{_zikir_kat(ad, kat)[1]}</div>'
                        f'<div class="kz-t">{ad}</div><div class="kz-o">{ok}</div>'
                        f'<div class="kz-bar"><i style="width:{yuzde}%"></i></div><div class="kz-d">{durum}</div></div>',
                        unsafe_allow_html=True,
                    )
                    st.button(ad, key=f"git_zk{i}", on_click=_zikir_ac, args=(i,))
        if bugun:
            with st.expander("Bugünün özeti"):
                st.table({"Zikir": list(bugun.keys()), "Sayı": list(bugun.values())})
        st.info("Namazdan sonra tesbihat için ana sayfadaki **Namaz Tesbihatı** kartına bakın.")
        return

    ad, ar, ok, an, hedef0 = ZIKIRLER[sec]
    k_ad, simge, renk = _zikir_kat(ad, st.session_state.get("zk_kat_s", ""))
    st.button("← Zikir listesi", on_click=_zikir_liste, key="zk_geri")
    st.markdown(f"### {simge} {ad}")
    st.caption("Temalar: " + ", ".join(t[0] for t in ZIKIR_TEMALARI if ad in t[3]))
    with st.container(border=True):
        arabic(ar, 1.7, center=True)
        st.markdown(f"<div style='text-align:center;font-size:.92rem'><i>{ok}</i><br><span style='opacity:.75'>{an}</span></div>", unsafe_allow_html=True)
    bilgi = ZIKIR_BILGI.get(ad)
    if bilgi:
        with st.container(border=True):
            st.markdown(f"**📖 Hakkında**  \n{bilgi[0]}")
            st.markdown(f"**🕰️ Ne zaman okunur**  \n{bilgi[1]}")
            st.markdown(f"**💭 Okurken düşün**  \n{bilgi[2]}")
    _zikir_sayac(sec, renk)


# ======================================================================
# modules/umre.py
# ======================================================================
def render_umre():
    st.title("🕋 Umre Rehberi")
    st.caption("Genel bilgilendirme amaçlıdır. Fıkhî ayrıntılar için Diyanet'e ve kafile rehberinize danışın.")
    t1, t2, t3, t4, t5 = st.tabs(["Adım adım", "Niyet ve Telbiye", "Tavaf Duaları", "Sa'y Duaları", "Hazırlık listesi"])

    with t1:
        for i, (baslik, metin) in enumerate(d.UMRE_ADIMLAR, 1):
            with st.container(border=True):
                st.markdown(f"**{i}. {baslik}**")
                st.write(metin)

    with t2:
        dua_block("Umre niyeti", *d.UMRE_NIYET)
        dua_block("Telbiye", *d.TELBIYE)

    with t3:
        st.info(d.TAVAF_NOT)
        _savt_paneli("tavaf", d.TAVAF_SAVT, d.TAVAF_DUALARI, False)

    with t4:
        st.info(d.SAY_NOT)
        _savt_paneli("say", d.SAY_SAVT, d.SAY_DUALARI, True)

    with t5:
        isaretli = set(get_prog("umre_hazirlik", []))
        yeni = set()
        for i, madde in enumerate(d.UMRE_KONTROL):
            if st.checkbox(madde, value=i in isaretli, key=f"umre_k_{i}"):
                yeni.add(i)
        if yeni != isaretli:
            set_prog("umre_hazirlik", sorted(yeni))
        st.progress(len(yeni) / len(d.UMRE_KONTROL), text=f"{len(yeni)}/{len(d.UMRE_KONTROL)} hazır")


# ======================================================================
# modules/rehber.py
# ======================================================================
# Mekke ve Medine gezi rehberi sayfaları.



def _sayfa(baslik: str, yerler: list, adab_anahtar: str):
    st.title(baslik)
    st.caption("Harita konumları yaklaşıktır. Ziyaret saatleri ve kurallar değişebilir, gitmeden önce güncel bilgi alın.")
    t1, t2, t3 = st.tabs(["Gezilecek yerler", "Harita", "Adab ve ipuçları"])
    with t1:
        for y in yerler:
            with st.expander(y["ad"]):
                st.write(y["not"])
                st.info(f"İpucu: {y['ipucu']}")
    with t2:
        st.map(pd.DataFrame(yerler)[["lat", "lon"]], zoom=11 if adab_anahtar == "mekke" else 11)
        st.table({"Yer": [y["ad"] for y in yerler]})
    with t3:
        for m in ADAB[adab_anahtar]:
            st.markdown(f"- {m}")


def render_mekke():
    _sayfa("🕋 Mekke Gezi Rehberi", MEKKE, "mekke")


def render_medine():
    _sayfa("🌴 Medine Gezi Rehberi", MEDINE, "medine")


# ======================================================================
# modules/dualar.py
# ======================================================================
def _dua_ac(i):
    st.session_state["dua_ac"] = i


def render_dualar():
    st.title("🤲 Günlük Dualar")
    ss = st.session_state
    ac = ss.get("dua_ac")
    if ac is not None and 0 <= ac < len(DUALAR):
        st.button("◀ Tüm dualar", key="dua_geri", on_click=_dua_ac, args=(None,))
        dua_block(*DUALAR[ac])
        c1, c2 = st.columns(2)
        c1.button("◀ Önceki", key="duan_onc", on_click=_dua_ac, args=((ac - 1) % len(DUALAR),), use_container_width=True)
        c2.button("Sonraki ▶", key="duan_snr", on_click=_dua_ac, args=((ac + 1) % len(DUALAR),), use_container_width=True)
        return
    st.write("Günlük hayatta sık okunan dualar. Kartlara dokunarak okunuşunu ve anlamını açın.")
    ara = st.text_input("Ara")
    liste = [(i, d) for i, d in enumerate(DUALAR) if not ara or ara.lower() in (d[0] + d[2] + d[3]).lower()]
    if not liste:
        st.info("Sonuç bulunamadı.")
    for r in range(0, len(liste), 2):
        with st.container(key=f"dkrow_{r}"):
            for kol, (i, (baslik, ar, ok, an)) in zip(st.columns(2), liste[r:r + 2]):
                with kol:
                    with st.container(key=f"kart_dk{i}"):
                        st.markdown(
                            f'<div class="dk-k"><span class="es-no">{i + 1}</span>'
                            f'<div class="ar dk-ar">{ar}</div><div class="es-ok-ad">{baslik}</div></div>',
                            unsafe_allow_html=True)
                        st.button("Aç", key=f"git_dk{i}", on_click=_dua_ac, args=(i,))


# ======================================================================
# modules/sureler.py
# ======================================================================
def _sure_ac(no):
    st.session_state["sure_ac"] = no


def render_sureler():
    st.title("🌙 Kısa Sûreler")
    ss = st.session_state
    no = ss.get("sure_ac")
    ezber = set(get_prog("ezber", []))
    if no not in KISA_SURELER:
        st.write("Namazda okunan ve ezberlenen sûreleri meal ve sesle öğrenin. Bir karta dokunarak sûreyi açın.")
        st.progress(len(ezber) / len(KISA_SURELER), text=f"Ezberlenen sûre: {len(ezber)}/{len(KISA_SURELER)}")
        k = _kuran_metni()
        liste = list(KISA_SURELER.items())
        for r in range(0, len(liste), 2):
            with st.container(key=f"srrow_{r}"):
                for kol, (sn, ad) in zip(st.columns(2), liste[r:r + 2]):
                    with kol:
                        with st.container(key=f"kart_sr{sn}"):
                            tik = " es-ok" if sn in ezber else ""
                            st.markdown(
                                f'<div class="dk-k{tik}"><span class="es-no">{sn}</span>'
                                f'<div class="ar sr-ar">{k["ad"][sn - 1]}</div><div class="es-ok-ad">{ad}{" ✓" if sn in ezber else ""}</div>'
                                f'<div class="es-an">{len(k["ay"][sn - 1])} ayet</div></div>',
                                unsafe_allow_html=True)
                            st.button("Aç", key=f"git_sr{sn}", on_click=_sure_ac, args=(sn,))
        return

    st.button("◀ Tüm sûreler", key="sure_geri", on_click=_sure_ac, args=(None,))
    st.subheader(f"{KISA_SURELER[no]} Sûresi ({no})")
    ezber = set(get_prog("ezber", []))
    ezberlendi = st.checkbox("Ezberledim", value=no in ezber, key=f"ezber_{no}")
    if ezberlendi and no not in ezber:
        ezber.add(no)
        set_prog("ezber", sorted(ezber))
    elif not ezberlendi and no in ezber:
        ezber.discard(no)
        set_prog("ezber", sorted(ezber))
    st.progress(len(ezber) / len(KISA_SURELER), text=f"Ezberlenen sûre: {len(ezber)}/{len(KISA_SURELER)}")

    kari = kari_sec()
    k = _kuran_metni()
    g = sum(len(k["ay"][i]) for i in range(no - 1))
    ar, ses = [], []
    for an, metin in enumerate(k["ay"][no - 1], 1):
        tam = metin
        ar.append({"text": tam, "numberInSurah": an, "surah": {"number": no, "englishName": k["tr"][no - 1]}})
        ses.append({"audio": f"https://cdn.islamic.network/quran/audio/{_KARI_BITRATE.get(kari, 128)}/{kari}/{g + an}.mp3"})
    meal = {}
    try:
        for x in api_get(f"/surah/{no}/tr.diyanet")["data"]["ayahs"]:
            meal[x["numberInSurah"]] = x["text"]
    except Exception:
        st.caption("Meal şu an alınamadı (meal için internet gerekir). Arapça, okunuş ve ses açık.")
    tr = [{"text": meal.get(a["numberInSurah"], "")} for a in ar]

    ayet_listesi(ar, tr, ses, sayfa_boyutu=8, key=f"sure{no}", hepsi_acik=True)


# ======================================================================
# modules/kible.py
# ======================================================================
KABE = (21.4225, 39.8262)

SEHIRLER = {
    "İstanbul": (41.0082, 28.9784), "Ankara": (39.9334, 32.8597), "İzmir": (38.4237, 27.1428),
    "Bursa": (40.1885, 29.0610), "Antalya": (36.8969, 30.7133), "Konya": (37.8746, 32.4932),
    "Adana": (37.0000, 35.3213), "Gaziantep": (37.0662, 37.3833), "Kayseri": (38.7312, 35.4787),
    "Trabzon": (41.0027, 39.7168), "Erzurum": (39.9000, 41.2700), "Diyarbakır": (37.9144, 40.2306),
    "Samsun": (41.2867, 36.3300), "Van": (38.4891, 43.4089), "Edirne": (41.6771, 26.5557),
    "Mekke": (21.3891, 39.8579), "Medine": (24.4709, 39.6122),
}


def kible_acisi(lat, lon):
    f1, f2 = radians(lat), radians(KABE[0])
    dl = radians(KABE[1] - lon)
    y = sin(dl) * cos(f2)
    x = cos(f1) * sin(f2) - sin(f1) * cos(f2) * cos(dl)
    aci = (degrees(atan2(y, x)) + 360) % 360
    a = sin((f2 - f1) / 2) ** 2 + cos(f1) * cos(f2) * sin(dl / 2) ** 2
    mesafe = 2 * 6371 * asin(sqrt(a))
    return aci, mesafe


def _yon(aci):
    adlar = ["Kuzey", "Kuzeydoğu", "Doğu", "Güneydoğu", "Güney", "Güneybatı", "Batı", "Kuzeybatı"]
    return adlar[int((aci + 22.5) // 45) % 8]


KIBLE_HTML = """<!doctype html><html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--fg:#1d2b26;--mut:#667;--g:#1b7f5a;--ring:#cfd8d4;--bg:#fff}
@media (prefers-color-scheme:dark){:root{--fg:#e8efe9;--mut:#9aa;--ring:#3a4640;--bg:#14181a}}
body{margin:0;font-family:system-ui,sans-serif;color:var(--fg);background:transparent;text-align:center}
.w{position:relative;width:min(300px,86vw);aspect-ratio:1;margin:8px auto}
.d{position:absolute;inset:0;border-radius:50%;border:6px solid var(--g);background:var(--bg);transition:transform .15s linear}
.d b{position:absolute;font-size:15px}
.n{top:6px;left:50%;transform:translateX(-50%);color:#c0392b}.s{bottom:6px;left:50%;transform:translateX(-50%)}.e{right:10px;top:50%;transform:translateY(-50%)}.o{left:10px;top:50%;transform:translateY(-50%)}
.k{position:absolute;inset:0;transition:transform .15s linear}
.k i{position:absolute;left:50%;top:7%;width:0;height:0;margin-left:-14px;border:14px solid transparent;border-bottom:44px solid var(--g);border-top:0}
.k u{position:absolute;left:50%;top:7%;margin-left:-5px;width:10px;height:43%;background:var(--g);border-radius:0 0 5px 5px;text-decoration:none}
.k span{position:absolute;left:50%;top:-2px;transform:translateX(-50%);font-size:22px}
.c{position:absolute;left:50%;top:50%;width:14px;height:14px;margin:-7px;border-radius:50%;background:var(--fg)}
button{font:inherit;font-weight:700;padding:12px 18px;border-radius:12px;border:0;background:var(--g);color:#fff;margin:4px}
button.a{background:transparent;color:var(--g);border:1px solid var(--g)}
#dm{font-size:1.05rem;font-weight:700;min-height:1.5em;margin-top:6px}.ok{color:var(--g)}
.m{color:var(--mut);font-size:.85rem;margin:4px 12px}
</style></head><body>
<div class="w"><div class="d" id="d"><b class="n">K</b><b class="s">G</b><b class="e">D</b><b class="o">B</b></div>
<div class="k" id="k"><span>🕋</span><u></u><i></i></div><div class="c"></div></div>
<div id="dm"></div>
<div><button id="bs">🧭 Pusulayı başlat</button><button class="a" id="bk">📍 Konumumu kullan</button></div>
<div class="m" id="msg">Telefonu düz tutun. Ok kıbleyi gösterir; kıbleye dönünce ok yukarıda durur ve titreşim olur.</div>
<script>
var ACI=__ACI__,LAT=__LAT__,LON=__LON__,H=null,ok=false;
function kib(la,lo){var r=Math.PI/180,k1=21.4225*r,k2=39.8262*r,p=la*r,dl=k2-lo*r;
 return (Math.atan2(Math.sin(dl)*Math.cos(k1),Math.cos(p)*Math.sin(k1)-Math.sin(p)*Math.cos(k1)*Math.cos(dl))/r+360)%360}
function ciz(){var k=document.getElementById("k"),d=document.getElementById("d"),dm=document.getElementById("dm");
 if(H===null){dm.innerHTML="Kıble açısı: "+ACI.toFixed(1)+"°";d.style.transform="rotate(0deg)";k.style.transform="rotate("+ACI+"deg)";return}
 d.style.transform="rotate("+(-H)+"deg)";k.style.transform="rotate("+(ACI-H)+"deg)";
 var f=((ACI-H)%360+540)%360-180;
 if(Math.abs(f)<5){dm.innerHTML='<span class="ok">✓ Kıbleye dönüksünüz</span>';if(!ok){ok=true;try{navigator.vibrate&&navigator.vibrate(60)}catch(e){}}}
 else{ok=false;dm.innerHTML="Kıble açısı: "+ACI.toFixed(1)+"° · "+(f>0?"sağa":"sola")+" "+Math.abs(Math.round(f))+"°"}}
function olay(e){var h=null;
 if(typeof e.webkitCompassHeading==="number")h=e.webkitCompassHeading;
 else if(e.absolute&&e.alpha!==null)h=(360-e.alpha)%360;
 else return;
 var o=(screen.orientation&&screen.orientation.angle)||0;H=(h+o)%360;ciz()}
var got=false;
function dinle(){window.addEventListener("deviceorientationabsolute",function(e){got=true;olay(e)},true);window.addEventListener("deviceorientation",function(e){got=true;olay(e)},true);
 setTimeout(function(){if(!got)document.getElementById("msg").textContent="Pusula sensörü okunamadı. Tarayıcı izni verilmemiş olabilir ya da cihazda sensör yok; sabit açıyı kullanın."},2500)}
document.getElementById("bs").onclick=function(){
 var DO=window.DeviceOrientationEvent;
 if(DO&&typeof DO.requestPermission==="function"){DO.requestPermission().then(function(r){if(r==="granted")dinle();else document.getElementById("msg").textContent="İzin verilmedi."}).catch(function(){document.getElementById("msg").textContent="İzin alınamadı."})}
 else if(DO){dinle()}else{document.getElementById("msg").textContent="Bu cihaz pusula sensörünü desteklemiyor."}
 this.textContent="🧭 Pusula açık"};
document.getElementById("bk").onclick=function(){var m=document.getElementById("msg");
 if(!navigator.geolocation){m.textContent="Konum desteklenmiyor.";return}
 m.textContent="Konum alınıyor…";
 navigator.geolocation.getCurrentPosition(function(p){ACI=kib(p.coords.latitude,p.coords.longitude);m.textContent="Konumunuza göre güncellendi.";ciz()},function(){m.textContent="Konum alınamadı, şehir seçimiyle hesaplanan açı kullanılıyor."},{timeout:10000})};
ciz();
</script></body></html>"""

def render_kible():
    st.title("🧭 Kıble Yönü")
    st.write("Bulunduğunuz yerden Kâbe'ye olan yönü hesaplayın. Canlı pusula için “Pusulayı başlat”a dokunun (telefonda çalışır).")
    mod = st.radio("Konum", ["Şehir seç", "Koordinat gir"], horizontal=True)
    if mod == "Şehir seç":
        sehir = st.selectbox("Şehir", list(SEHIRLER), index=0)
        lat, lon = SEHIRLER[sehir]
    else:
        c1, c2 = st.columns(2)
        lat = c1.number_input("Enlem", -90.0, 90.0, 41.0082, format="%.4f")
        lon = c2.number_input("Boylam", -180.0, 180.0, 28.9784, format="%.4f")
    aci, mesafe = kible_acisi(lat, lon)
    c1, c2, c3 = st.columns(3)
    c1.metric("Kıble açısı", f"{aci:.1f}°")
    c2.metric("Yön", _yon(aci))
    c3.metric("Kâbe'ye mesafe", f"{mesafe:,.0f} km".replace(",", "."))
    import streamlit.components.v1 as components
    components.html(KIBLE_HTML.replace("__ACI__", f"{aci:.2f}").replace("__LAT__", str(lat)).replace("__LON__", str(lon)), height=470)
    st.caption("Hesap büyük daire yöntemiyle yapılır. Mıknatıslı pusulalarda manyetik sapmayı hesaba katın.")


# ======================================================================
# modules/hatim.py
# ======================================================================
def _hatim_oran(no, okunan, ilerleme):
    if no in okunan:
        return 1.0
    toplam = len(_cuz_sayfalari(no))
    return min(int(ilerleme.get(str(no), 0)), toplam) / toplam if toplam else 0.0


def _hatim_ac(no):
    st.session_state["hatim_ac"] = no


def _hatim_oku(no):
    _cuz_sec(no, sf=int(get_prog("hatim_ilerleme", {}).get(str(no), 0)))
    st.session_state["cuz_mod"] = "📖 Oku"
    _git("cuzler")


def _hatim_bitir(no):
    okunan = set(get_prog("hatim", []))
    okunan.add(no)
    set_prog("hatim", sorted(okunan))


def _hatim_sifirla_cuz(no):
    okunan = set(get_prog("hatim", []))
    okunan.discard(no)
    set_prog("hatim", sorted(okunan))
    il = dict(get_prog("hatim_ilerleme", {}))
    il.pop(str(no), None)
    set_prog("hatim_ilerleme", il)


def render_hatim():
    st.title("✅ Hatim Takibi")
    ss = st.session_state
    okunan = set(get_prog("hatim", []))
    il = get_prog("hatim_ilerleme", {})
    oranlar = {no: _hatim_oran(no, okunan, il) for no, *_ in CUZLER}
    tam = sum(oranlar.values())
    ac = ss.get("hatim_ac")

    if ac in oranlar:
        no, ad, _, ay = CUZLER[ac - 1]
        toplam = len(_cuz_sayfalari(no))
        st.button("◀ Tüm cüzler", key="hm_geri", on_click=_hatim_ac, args=(None,))
        st.subheader(f"{no}. Cüz · {ad}")
        yuzde = round(oranlar[no] * 100)
        st.markdown(f'<div class="hm-buyuk" style="--o:{yuzde}%"><b>{no}</b><span>%{yuzde}</span></div>', unsafe_allow_html=True)
        st.caption(f"{ad} Sûresi {ay}. ayetle başlar · {toplam} sayfa")
        st.button("📖 Okumaya devam et" if il.get(str(no)) and no not in okunan else "📖 Oku", key="hm_oku", type="primary", on_click=_hatim_oku, args=(no,), use_container_width=True)
        c1, c2 = st.columns(2)
        c1.button("✓ Cüzü bitirdim", key="hm_bitir", on_click=_hatim_bitir, args=(no,), disabled=no in okunan, use_container_width=True)
        c2.button("Sıfırla", key="hm_sifirla", on_click=_hatim_sifirla_cuz, args=(no,), use_container_width=True)
        return

    st.write("Her cüzün karesi, okudukça içi dolar. Cüz okuma ekranında sayfaları çevirdikçe ilerleme kendiliğinden işlenir.")
    st.progress(min(tam / 30, 1.0), text=f"Hatim: %{round(tam / 30 * 100)} · {len(okunan)}/30 cüz tamamlandı")
    for i in range(0, 30, 5):
        with st.container(key=f"hmrow_{i}"):
            for kol, (no, ad, _, ay) in zip(st.columns(5), CUZLER[i:i + 5]):
                with kol:
                    yuzde = round(oranlar[no] * 100)
                    with st.container(key=f"kart_hm{no}"):
                        st.markdown(f'<div class="hm-k{" hm-ok" if no in okunan else ""}" style="--o:{yuzde}%"><b>{no}</b><small>{"✓" if no in okunan else f"%{yuzde}"}</small></div>', unsafe_allow_html=True)
                        st.button(f"{no}", key=f"git_hm{no}", on_click=_hatim_ac, args=(no,))
    if len(okunan) == 30:
        st.success("Hatmi tamamladınız, Allah kabul etsin! 🤲")
        if st.button("Yeni hatim başlat"):
            set_prog("hatim", [])
            set_prog("hatim_ilerleme", {})
            st.rerun()


# ======================================================================
# Tecvid dersleri
# ======================================================================
TECVID = [
    {
        "id": "med", "baslik": "Med (uzatma)",
        "ozet": "Med harfleri (ا و ي) sesi uzatır. Uzatma süresi hareke (bir parmağı açıp kapatma süresi) ile ölçülür.",
        "kurallar": [
            {"ad": "Medd-i tabiî (asli)", "tanim": "Üstünden sonra elif, esreden sonra sakin ye, ötreden sonra sakin vav gelir ve sonrasında hemze veya sukun yoktur. Süresi 2 harekedir; ne eksik ne fazla.",
             "ornek": ["قَالَ", "يَقُولُ", "قِيلَ"]},
            {"ad": "Medd-i muttasıl", "tanim": "Med harfinden sonra aynı kelimede hemze gelir. Okumak vâciptir; 4-5 hareke uzatılır.",
             "ornek": ["جَآءَ", "ٱلسَّمَآءِ"]},
            {"ad": "Medd-i munfasıl", "tanim": "Med harfi bir kelimenin sonunda, hemze sonraki kelimenin başındadır. Çoğu okuyuş şeklinde 4-5 hareke uzatılır.",
             "ornek": ["إِنَّآ أَعْطَيْنَٰكَ", "يَـٰٓأَيُّهَا ٱلنَّاسُ"]},
            {"ad": "Medd-i lâzım", "tanim": "Med harfinden sonra aynı kelimede sükûnlu veya şeddeli harf gelir. Her zaman 6 hareke uzatılır.",
             "ornek": ["ٱلضَّآلِّينَ", "ٱلْحَآقَّةُ"]},
            {"ad": "Medd-i ârız", "tanim": "Med harfinden sonra gelen harf, ayet sonunda durulduğu için sükûn alır. Vakıfta 2, 4 veya 6 hareke uzatılır; geçerken uzatılmaz.",
             "ornek": ["نَسْتَعِينُ", "ٱلرَّحِيمِ"]},
            {"ad": "Medd-i lîn", "tanim": "Fetha ile okunan harften sonra sükûnlu vav veya ye gelir ve durulur. Vakıfta 2, 4 veya 6 hareke uzatılır.",
             "ornek": ["قُرَيْشٍ", "خَوْفٍ"]},
        ],
        "not": "Muttasıl ve munfasıl med süreleri okuma ekollerine ve rivayetlere göre 4, 5 hatta 6 hareke arasında değişebilir. Hocanızın öğrettiği şekli esas alın.",
    },
    {
        "id": "nun", "baslik": "Nun-ı sâkin ve tenvin",
        "ozet": "Sükûnlu nun (نْ) veya tenvinden (ـً ـٍ ـٌ) sonra gelen harfe göre dört şekilde okunur.",
        "kurallar": [
            {"ad": "İzhâr (açık okuma)", "harfler": "ء ه ع ح غ خ (altı boğaz harfi)",
             "tanim": "Nun veya tenvin, sonraki boğaz harfi yüzünden gunnesiz ve net okunur.",
             "ornek": ["أَنْعَمْتَ", "مَنْ ءَامَنَ", "مِنْ خَيْرٍ", "كُفُوًا أَحَدٌ"]},
            {"ad": "İdgâm bi-gunne (genizden birleştirme)", "harfler": "ي ن م و (يَنْمُو)",
             "tanim": "Nun veya tenvin sonraki harfe katılır ve 2 hareke gunne yapılır.",
             "ornek": ["فَمَن يَعْمَلْ", "مِن مَّآءٍ", "مِن وَالٍ", "يَوْمَئِذٍ يَصْدُرُ"],
             "ipucu": "Aynı kelimede nun'dan sonra ye veya vav gelirse idgâm olmaz, izhâr yapılır (ٱلدُّنْيَا, بُنْيَٰنٌ gibi)."},
            {"ad": "İdgâm bilâ-gunne (gunnesiz birleştirme)", "harfler": "ل ر",
             "tanim": "Nun veya tenvin lâm ya da râ'ya gunnesiz katılır.",
             "ornek": ["مِّن رَّبِّهِمْ", "هُدًى لِّلْمُتَّقِينَ", "غَفُورٌ رَّحِيمٌ"]},
            {"ad": "İklâb (çevirme)", "harfler": "ب",
             "tanim": "Nun veya tenvin mim sesine çevrilir ve dudaklar kapanmadan gunneyle okunur.",
             "ornek": ["مِنۢ بَعْدِ", "سَمِيعٌۢ بَصِيرٌ", "أَنۢبِئْهُم"]},
            {"ad": "İhfâ (gizleme)", "harfler": "ت ث ج د ذ ز س ش ص ض ط ظ ف ق ك (15 harf)",
             "tanim": "Nun veya tenvin izhâr ile idgâm arasında bir hâlde, gunneyle gizlenerek okunur.",
             "ornek": ["أَنتُمْ", "مِن قَبْلُ", "مَن دَسَّىٰهَا", "مُنذِرٌ", "عَذَابًا شَدِيدًا"],
             "ipucu": "Ezber beyti: صِفْ ذَا ثَنَا كَمْ جَادَ شَخْصٌ قَدْ سَمَا دُمْ طَيِّبًا زِدْ فِي تُقًى ضَعْ ظَالِمَا"},
        ],
        "not": "Altı izhâr harfi, dört idgâm bi-gunne harfi (yenmû), iki idgâm bilâ-gunne harfi (lâm, râ), bir iklâb harfi (be) ve on beş ihfâ harfi toplam 28 harfi kapsar.",
    },
    {
        "id": "mim", "baslik": "Mim-i sâkin",
        "ozet": "Sükûnlu mimden (مْ) sonra gelen harfe göre üç şekilde okunur.",
        "kurallar": [
            {"ad": "İhfâ-i şefevî", "harfler": "ب",
             "tanim": "Mim, be harfinden önce gunneyle gizlenerek okunur, dudaklar tam kapanmaz.",
             "ornek": ["تَرْمِيهِم بِحِجَارَةٍ"]},
            {"ad": "İdgâm-ı misleyn (şefevî)", "harfler": "م",
             "tanim": "Mim'den sonra mim gelirse ikisi birleşir, 2 hareke gunne yapılır.",
             "ornek": ["لَهُم مَّا يَشَآءُونَ"]},
            {"ad": "İzhâr-ı şefevî", "harfler": "ب ve م dışındaki 26 harf",
             "tanim": "Mim net okunur. Vav ve fe harflerinden önce mim'i gizlememeye özen gösterilir.",
             "ornek": ["عَلَيْهِمْ غَيْرِ"]},
        ],
    },
    {
        "id": "gunne", "baslik": "Gunne ve şedde",
        "ozet": "Şeddeli nun (نّ) ve şeddeli mim (مّ) her zaman 2 hareke genizden gunneyle okunur.",
        "kurallar": [
            {"ad": "Gunne", "tanim": "Nun ve mim şeddeli olduğunda ses geniz yolundan 2 hareke süreyle uzatılır.",
             "ornek": ["إِنَّ", "ثُمَّ", "ٱلْجِنَّةِ", "ٱلنَّاسِ"]},
        ],
    },
    {
        "id": "kalkale", "baslik": "Kalkale",
        "ozet": "Sükûnlu olan ق ط ب ج د harflerinde (قُطْبُ جَدٍّ) sesin hafifçe sekmesi.",
        "kurallar": [
            {"ad": "Kalkale harfleri", "harfler": "ق ط ب ج د",
             "tanim": "Bu harfler sükûnluyken, kelime ortasında da sonunda da, hafifçe zıplatılarak okunur. Vakıfta kalkale daha belirgindir.",
             "ornek": ["ٱلْفَلَقِ", "أَحَدٌ", "يَقْطَعُونَ", "ٱلْأَبْتَرُ", "يَجْعَلُونَ"]},
        ],
    },
    {
        "id": "lafza", "baslik": "Lafza-i Celâl ve Râ",
        "ozet": "Allah lafzındaki lâm ve râ harfi, öncesindeki harekeye göre kalın veya ince okunur.",
        "kurallar": [
            {"ad": "Lafza-i Celâl (Allah)", "tanim": "Öncesinde fetha veya ötre varsa lâm kalın okunur. Öncesinde esre varsa ince okunur.",
             "ornek": ["قُلْ هُوَ ٱللَّهُ", "إِنَّ ٱللَّهَ", "بِسْمِ ٱللَّهِ", "لِلَّهِ"],
             "ipucu": "Kalın: قُلْ هُوَ ٱللَّهُ, إِنَّ ٱللَّهَ. İnce: بِسْمِ ٱللَّهِ, لِلَّهِ."},
            {"ad": "Râ harfi", "tanim": "Fetha veya ötreli râ kalın okunur. Esreli râ ince okunur. Sükûnlu râ'dan önce esre varsa ince, fetha veya ötre varsa kalın okunur.",
             "ornek": ["رَبِّ", "رِجَالٌ", "فِرْعَوْنَ", "قُرْآنٌ"]},
            {"ad": "Kalın harfler (hurûf-ı müstaliye)", "harfler": "خ ص ض غ ط ق ظ (خُصَّ ضَغْطٍ قِظْ)",
             "tanim": "Bu yedi harf her zaman kalın okunur."},
        ],
    },
    {
        "id": "vakf", "baslik": "Vakıf işaretleri",
        "ozet": "Mushaflardaki küçük işaretler, nerede durulacağını ve nerede durulmayacağını gösterir.",
        "kurallar": [
            {"ad": "م  Vakf-ı lâzım", "tanim": "Durulması gereken yer. Geçilirse anlam bozulabilir."},
            {"ad": "ط  Vakf-ı mutlak", "tanim": "Cümle bitmiştir, durmak güzeldir."},
            {"ad": "ج  Vakf-ı câiz", "tanim": "Durmak da geçmek de caizdir."},
            {"ad": "ز  Vakf-ı mücevvez", "tanim": "Durmak caiz, geçmek daha iyidir."},
            {"ad": "ص  Vakf-ı murahhas", "tanim": "Zorunlu olunca durulabilir, geçmek daha iyidir."},
            {"ad": "لا  Vakf yapılmaz", "tanim": "Burada durulmaz. Ayet sonunda geliyorsa durulabilir."},
            {"ad": "∴  Muʿânaka", "tanim": "Üç noktalı iki yerden birinde durulur; ikisinde birden durulmaz."},
        ],
        "not": "Bu işaretlerin yazılışı ve bazı anlamları mushaf baskısına göre farklılık gösterebilir (örneğin Medine mushafındaki صلى ve قلى). Kullandığınız mushafın başındaki açıklamaya bakın.",
    },
]

# (soru, Arapça metin, doğru, [yanlışlar], açıklama)
TECVID_SORULAR = [
    ("Bu kelimedeki med hangisidir?", "قَالَ", "Medd-i tabiî", ["Medd-i muttasıl", "Medd-i lâzım", "Medd-i lîn"], "Elif'ten sonra hemze ya da sükûn yok; 2 hareke uzatılır."),
    ("Bu kelimedeki med hangisidir?", "جَآءَ", "Medd-i muttasıl", ["Medd-i tabiî", "Medd-i munfasıl", "Medd-i ârız"], "Med harfinden sonra aynı kelimede hemze var."),
    ("Bu ifadedeki med hangisidir?", "إِنَّآ أَعْطَيْنَٰكَ", "Medd-i munfasıl", ["Medd-i muttasıl", "Medd-i lâzım", "Medd-i tabiî"], "Med harfi bir kelimenin sonunda, hemze sonraki kelimenin başında."),
    ("Bu kelimedeki med hangisidir?", "ٱلضَّآلِّينَ", "Medd-i lâzım", ["Medd-i tabiî", "Medd-i lîn", "Medd-i munfasıl"], "Med harfinden sonra şeddeli harf var; 6 hareke uzatılır."),
    ("Bu kelimedeki med hangisidir?", "قُرَيْشٍ", "Medd-i lîn", ["Medd-i tabiî", "Medd-i lâzım", "Medd-i muttasıl"], "Fetha ile okunan harften sonra sükûnlu ye var."),
    ("Medd-i lâzım kaç hareke uzatılır?", "", "6 hareke", ["2 hareke", "3 hareke", "1 hareke"], "Medd-i lâzım her zaman 6 hareke uzatılır."),
    ("Medd-i tabiî kaç hareke uzatılır?", "", "2 hareke", ["4 hareke", "6 hareke", "8 hareke"], "Tabiî med 2 hareke, yani kısa ve doğal bir uzatmadır."),
    ("Bu ifadede hangi kural uygulanır?", "أَنْعَمْتَ", "İzhâr", ["İdgâm", "İklâb", "İhfâ"], "Nun sâkinden sonra boğaz harfi (ع) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "فَمَن يَعْمَلْ", "İdgâm bi-gunne", ["İzhâr", "İdgâm bilâ-gunne", "İklâb"], "Nun'dan sonra ye (ي) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِّن رَّبِّهِمْ", "İdgâm bilâ-gunne", ["İdgâm bi-gunne", "İhfâ", "İzhâr"], "Nun'dan sonra râ (ر) gelmiş; gunnesiz birleşir."),
    ("Bu ifadede hangi kural uygulanır?", "سَمِيعٌۢ بَصِيرٌ", "İklâb", ["İzhâr", "İhfâ", "İdgâm bi-gunne"], "Tenvinden sonra be (ب) gelmiş; mim'e çevrilir."),
    ("Bu ifadede hangi kural uygulanır?", "أَنتُمْ", "İhfâ", ["İzhâr", "İklâb", "İdgâm bilâ-gunne"], "Nun'dan sonra te (ت) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِن قَبْلُ", "İhfâ", ["İzhâr", "İdgâm bi-gunne", "İklâb"], "Nun'dan sonra kaf (ق) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِنْ هَادٍ", "İzhâr", ["İhfâ", "İklâb", "İdgâm bilâ-gunne"], "Nun'dan sonra he (ه) gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "تَرْمِيهِم بِحِجَارَةٍ", "İhfâ-i şefevî", ["İdgâm-ı misleyn", "İzhâr-ı şefevî", "İklâb"], "Mim'den sonra be (ب) gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "لَهُم مَّا يَشَآءُونَ", "İdgâm-ı misleyn", ["İhfâ-i şefevî", "İzhâr-ı şefevî", "İklâb"], "Mim'den sonra mim gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "عَلَيْهِمْ غَيْرِ", "İzhâr-ı şefevî", ["İhfâ-i şefevî", "İdgâm-ı misleyn", "İdgâm bi-gunne"], "Mim'den sonra gayn (غ) gelmiş; mim net okunur."),
    ("Kalkale harfleri hangileridir?", "", "ق ط ب ج د", ["ء ه ع ح غ خ", "ي ن م و", "ل ر"], "Kalkale harfleri: قُطْبُ جَدٍّ."),
    ("Aşağıdaki hangi harf grubu izhâr harfleridir?", "", "ء ه ع ح غ خ", ["ق ط ب ج د", "ي ن م و", "ت ث ج د ذ"], "Altı boğaz harfi izhâr harfleridir."),
    ("İdgâm bi-gunne harfleri hangisidir?", "", "ي ن م و", ["ل ر", "ء ه ع", "ق ط ب"], "İdgâm bi-gunne harfleri يَنْمُو kelimesinde toplanır."),
    ("İhfâ harflerinin sayısı kaçtır?", "", "15", ["6", "4", "10"], "İhfâ harfleri 15 tanedir."),
    ("Şeddeli nun ve mimde ne yapılır?", "إِنَّ", "2 hareke gunne", ["Kalkale", "İklâb", "Uzatma yapılmaz"], "Şeddeli nun ve mim her zaman gunneyle okunur."),
    ("Bu ifadedeki Allah lafzı nasıl okunur?", "قُلْ هُوَ ٱللَّهُ", "Kalın (lâm kalın)", ["İnce (lâm ince)", "Gunneli", "Kalkaleli"], "Önceki harf ötreli olduğu için lâm kalın okunur."),
    ("Bu ifadedeki Allah lafzı nasıl okunur?", "بِسْمِ ٱللَّهِ", "İnce (lâm ince)", ["Kalın (lâm kalın)", "Gunneli", "Kalkaleli"], "Önceki harf esreli olduğu için lâm ince okunur."),
    ("Bu işaret ne anlama gelir?", "م", "Vakf-ı lâzım (durulmalı)", ["Vakf-ı mutlak", "Vakf yapılmaz", "Vakf-ı câiz"], "م işareti durulması gereken yeri gösterir."),
    ("Bu işaret ne anlama gelir?", "لا", "Burada durulmaz", ["Durmak şarttır", "Durmak güzeldir", "Sadece uzatma yapılır"], "Lâ işareti, ayet sonu olmadıkça durulmayacağını gösterir."),
]


def _tecvid_ders():
    ogrenilen = set(get_prog("tecvid_ogrenildi", []))
    st.progress(len(ogrenilen) / len(TECVID), text=f"Öğrenilen konu: {len(ogrenilen)}/{len(TECVID)}")
    adlar = [k["baslik"] for k in TECVID]
    secim = st.selectbox("Konu seçin", adlar)
    konu = TECVID[adlar.index(secim)]
    st.write(konu["ozet"])
    for k in konu["kurallar"]:
        with st.container(border=True):
            st.markdown(f"**{k['ad']}**")
            if k.get("harfler"):
                st.markdown(f"Harfler: **{k['harfler']}**")
            st.write(k["tanim"])
            for ar in k.get("ornek", []):
                c1, c2 = st.columns([2, 3])
                with c1:
                    arabic(ar, 1.8, center=True)
                with c2:
                    st.markdown(f"<div style='padding-top:14px;opacity:.8'><i>{okunus(ar)}</i></div>", unsafe_allow_html=True)
            if k.get("ipucu"):
                st.info(k["ipucu"])
    if konu.get("not"):
        st.caption(konu["not"])
    if st.checkbox("Bu konuyu öğrendim", value=konu["id"] in ogrenilen, key=f"tecvid_ok_{konu['id']}"):
        ogrenilen.add(konu["id"])
    else:
        ogrenilen.discard(konu["id"])
    if ogrenilen != set(get_prog("tecvid_ogrenildi", [])):
        set_prog("tecvid_ogrenildi", sorted(ogrenilen))


def _tecvid_test():
    ss = st.session_state
    ss.setdefault("tq_dogru", 0)
    ss.setdefault("tq_toplam", 0)
    ss.setdefault("tq_n", 0)
    if "tq_i" not in ss:
        ss.tq_i = random.randrange(len(TECVID_SORULAR))
        ss.tq_kontrol = False
    en_iyi = get_prog("tecvid_en_iyi", 0)
    c1, c2, c3 = st.columns(3)
    c1.metric("Doğru", ss.tq_dogru)
    c2.metric("Toplam", ss.tq_toplam)
    c3.metric("En iyi doğru sayısı", en_iyi)

    soru, ar, dogru, yanlis, aciklama = TECVID_SORULAR[ss.tq_i]
    secenek = [dogru] + yanlis
    random.Random(ss.tq_i * 100 + ss.tq_n).shuffle(secenek)
    st.markdown(f"**{soru}**")
    if ar:
        arabic(ar, 2.6, center=True)
    secim = st.radio("Cevabınız", secenek, index=None, key=f"tq_r_{ss.tq_i}_{ss.tq_n}", label_visibility="collapsed")
    if not ss.tq_kontrol:
        if st.button("Kontrol et", disabled=secim is None, key="tq_k"):
            ss.tq_kontrol = True
            ss.tq_toplam += 1
            ss.tq_sonuc = secim == dogru
            ss.tq_dogru += int(ss.tq_sonuc)
            if ss.tq_dogru > en_iyi:
                set_prog("tecvid_en_iyi", ss.tq_dogru)
            st.rerun()
    else:
        if ss.tq_sonuc:
            st.success(f"Doğru! {aciklama}")
        else:
            st.error(f"Yanlış. Doğru cevap: {dogru}. {aciklama}")
        if st.button("Sonraki soru", key="tq_s"):
            ss.tq_i = random.randrange(len(TECVID_SORULAR))
            ss.tq_n += 1
            ss.tq_kontrol = False
            st.rerun()
    if st.button("Skoru sıfırla", key="tq_sf"):
        ss.tq_dogru = 0
        ss.tq_toplam = 0
        st.rerun()


def render_tecvid():
    st.title("🎓 Tecvid Dersleri")
    st.caption("Kur'an'ı kurallarına uygun okumak için temel tecvid bilgileri. Ayrıntılar ve doğru telaffuz için bir hocadan ders almanız önerilir.")
    t1, t2 = st.tabs(["Dersler", "Test"])
    with t1:
        _tecvid_ders()
    with t2:
        _tecvid_test()


# ======================================================================
# modules/home.py
# ======================================================================
# Ana panel, kart menüleri ve sayfa yönlendirme.


CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Amiri:wght@400;700&display=swap');
.ar{font-family:'Amiri','Scheherazade New','Traditional Arabic',serif;direction:rtl;line-height:2;}

/* başlık bandı */
.hero{background:linear-gradient(135deg,#0f5c3f 0%,#1b7f5a 60%,#2a9a72 100%);color:#fff;border-radius:20px;padding:26px 28px;margin-bottom:18px;position:relative;overflow:hidden}
.hero::after{content:"﷽";position:absolute;right:18px;top:-6px;font-family:'Amiri',serif;font-size:5.5rem;opacity:.13;line-height:1.3;pointer-events:none}
.hero h1{margin:0;color:#fff;font-size:1.9rem;padding:0}
.hero p{margin:6px 0 0;opacity:.92;font-size:1rem}

/* ilerleme özeti */
.oz{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:4px 0 4px}
.oz-k{border:1px solid rgba(128,128,128,.28);border-radius:14px;padding:10px 14px;background:rgba(128,128,128,.06);display:flex;flex-direction:column;gap:1px}
.oz-k span{font-size:.78rem;opacity:.7;text-transform:uppercase;letter-spacing:.05em;font-weight:700}
.oz-k b{font-size:1.55rem;line-height:1.2}
.oz-k small{opacity:.6;font-size:.78rem}

/* bölüm başlıkları */
.grup{display:flex;align-items:center;gap:10px;margin:26px 0 10px;font-weight:800;font-size:1.05rem}
.grup i{display:block;width:10px;height:10px;border-radius:3px;background:var(--c)}

/* tıklanabilir kartlar */
[class*="st-key-kart_"]{box-sizing:border-box;position:relative;gap:0!important;border:1px solid rgba(128,128,128,.28);border-radius:16px;padding:14px 16px;background:rgba(128,128,128,.06);transition:transform .14s ease,box-shadow .14s ease,border-color .14s ease;cursor:pointer;height:100%}
[class*="st-key-kart_"]:hover{transform:translateY(-3px);border-color:var(--c);box-shadow:0 8px 20px color-mix(in srgb,var(--c) 24%,transparent)}
[class*="st-key-kart_"]:active{transform:translateY(-1px) scale(.992)}
[class*="st-key-kart_"]:has(button:focus-visible){outline:2px solid var(--c);outline-offset:2px}
[class*="st-key-kart_"] [class*="st-key-git_"]{position:absolute;inset:0;margin:0;width:100%;height:100%;z-index:5}
[class*="st-key-kart_"] [class*="st-key-git_"] [data-testid="stButton"],
[class*="st-key-kart_"] [class*="st-key-git_"] button{width:100%;height:100%;min-height:0;opacity:0;cursor:pointer}
.kt{display:flex;align-items:center;gap:14px}
.kt-ic{flex:none;width:54px;height:54px;display:grid;place-items:center;font-size:1.75rem;border-radius:15px;background:color-mix(in srgb,var(--c) 16%,transparent)}
.kt-b{min-width:0}
.kt-t{font-weight:800;font-size:1.02rem;line-height:1.25}
.kt-d{opacity:.68;font-size:.85rem;margin-top:3px;line-height:1.35}
/* elifba yolu */
.eys{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 14px}
.eyn{width:38px;height:38px;border-radius:50%;display:grid;place-items:center;font-weight:800;background:rgba(128,128,128,.2)}
.eyn.open{background:#1b7f5a;color:#fff}
.eyn.done{background:#e5a500;color:#fff}
.eyn.lock{opacity:.55}
.eyn.sel{outline:3px solid #2b70c9;outline-offset:2px}
.eyh{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:4px 0}
.eyh-a{font-size:1.9rem;direction:rtl;min-width:7.5rem}
.kt-go{margin-left:auto;flex:none;font-size:1.7rem;line-height:1;opacity:.3;transition:transform .14s ease,opacity .14s ease,color .14s ease}
[class*="st-key-kart_"]:hover .kt-go{opacity:1;color:var(--c);transform:translateX(4px)}
.st-key-zk_halka{position:relative;width:min(176px,50vw);margin:0 auto}
.st-key-zk_halka [class*="st-key-zk_art"]{position:absolute;inset:0;margin:0;z-index:5;width:100%;height:100%}
.st-key-zk_halka [class*="st-key-zk_art"] [data-testid="stButton"],.st-key-zk_halka button{width:100%;height:100%;min-height:0;opacity:0;border-radius:50%;cursor:pointer;touch-action:manipulation}
.st-key-zk_halka:active svg{transform:scale(.97)}.st-key-zk_halka svg{transition:transform .08s}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_zk"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_zk"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_zk"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-kart_zk"]{padding:12px 10px!important;border-top:4px solid var(--c)!important;background:linear-gradient(165deg,color-mix(in srgb,var(--c) 10%,transparent),rgba(128,128,128,.05))!important}
.kz{text-align:center;display:flex;flex-direction:column;align-items:center;gap:4px;min-height:9.2rem}
.kz-ic{width:46px;height:46px;display:grid;place-items:center;font-size:1.6rem;border-radius:14px;background:color-mix(in srgb,var(--c) 18%,transparent)}
.kz-t{font-weight:800;font-size:.95rem;line-height:1.25;overflow-wrap:anywhere}
.kz-o{opacity:.7;font-size:.74rem;line-height:1.3;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.kz-bar{width:100%;height:5px;border-radius:9px;background:rgba(128,128,128,.22);margin-top:auto;overflow:hidden}
.kz-bar i{display:block;height:100%;background:var(--c);border-radius:9px}
.kz-d{font-size:.78rem;font-weight:700;color:var(--c)}
html,body,[data-testid="stApp"],[data-testid="stAppViewContainer"],[data-testid="stMain"],[data-testid="stMainBlockContainer"]{overflow-x:hidden!important;max-width:100vw}
[class*="st-key-zk_kat"],[class*="st-key-zk_kat"] [data-testid="stRadio"]{max-width:100%!important;min-width:0!important;overflow:hidden}
[class*="st-key-zk_kat"] label{position:relative;overflow:hidden}
[class*="st-key-zk_kat"] label input{position:absolute!important;left:0!important;top:0!important;width:100%!important;height:100%!important;margin:0!important;opacity:0}
[class*="st-key-zk_kat"] [role="radiogroup"]{width:100%;margin:0!important;padding-right:0!important;touch-action:pan-x}
[class*="st-key-zk_kat"] [role="radiogroup"]>label:last-child{margin-right:0!important}
[class*="st-key-zk_kat"] [role="radiogroup"]{max-width:100%;overscroll-behavior-x:contain}
[class*="st-key-zk_kat"] [role="radiogroup"]{flex-wrap:nowrap!important;overflow-x:auto;gap:.4rem!important;padding-bottom:.35rem;scrollbar-width:none}
[class*="st-key-zk_kat"] [role="radiogroup"]::-webkit-scrollbar{display:none}
[class*="st-key-zk_kat"] label{flex:none;white-space:nowrap;border:1px solid rgba(128,128,128,.35);border-radius:12px;padding:.3rem .75rem!important;margin:0!important;background:rgba(128,128,128,.07);cursor:pointer}
[class*="st-key-zk_kat"] label>div:first-child{display:none!important}
[class*="st-key-zk_kat"] label:has(input:checked){background:#1b7f5a;border-color:#1b7f5a}
[class*="st-key-zk_kat"] label:has(input:checked) p{color:#fff!important}
[class*="st-key-zk_kat"] label p{font-size:.85rem;font-weight:600;margin:0}
.st-key-kart_esk{--c:#1b7f5a;min-height:15rem;display:flex;align-items:center;justify-content:center;padding:1.2rem 1rem!important;border-top:4px solid var(--c)!important;background:linear-gradient(165deg,color-mix(in srgb,var(--c) 10%,transparent),rgba(184,150,62,.10))!important;margin-bottom:.6rem}
.esk-k{text-align:center;display:flex;flex-direction:column;align-items:center;gap:.35rem;width:100%}
.esk-no{font-size:.75rem;font-weight:800;color:var(--c);opacity:.85}
.esk-ar{font-size:4.2rem!important;line-height:1.5;text-align:center!important}
.esk-ok{font-weight:800;font-size:1.25rem;color:var(--c)}
.esk-an{opacity:.85;font-size:.95rem;line-height:1.4;max-width:26rem}
.esk-ip{opacity:.35;font-size:1.3rem}
[data-testid="stHorizontalBlock"]:has([class*="st-key-esn_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-esn_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-esn_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
.st-key-kart_esk [class*="st-key-git_esk"]{position:absolute;inset:0;margin:0;width:100%;height:100%;z-index:5}
[data-testid="stHorizontalBlock"]:has([class*="st-key-esk_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-esk_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-esk_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-esk_"]{background:linear-gradient(165deg,rgba(27,127,90,.10),rgba(184,150,62,.12));border:1px solid rgba(184,150,62,.45);border-radius:18px;padding:.7rem .5rem .35rem;box-shadow:0 2px 8px rgba(0,0,0,.06);margin-bottom:.35rem}
.es-kart{position:relative;text-align:center;padding-top:.2rem}
.es-no{position:absolute;top:0;left:.2rem;font-size:.7rem;font-weight:800;color:#1b7f5a;background:rgba(27,127,90,.14);border-radius:99px;padding:1px 8px}
.es-ar{font-size:2.1rem!important;line-height:1.7;text-align:center!important;margin-top:.9rem}
.es-ok-ad{font-weight:800;font-size:1rem;color:#1b7f5a}
.es-an{font-size:.78rem;opacity:.8;line-height:1.3;min-height:2rem;margin-bottom:.2rem}
.es-ok .es-no{background:#1b7f5a;color:#fff}
[class*="st-key-esk_"] label p{font-size:.8rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_dk"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_dk"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_dk"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-kart_dk"]{--c:#b8963e;padding:.7rem .5rem!important;border:1px solid rgba(184,150,62,.45)!important;border-radius:18px!important;background:linear-gradient(165deg,rgba(27,127,90,.10),rgba(184,150,62,.12))!important;margin-bottom:.35rem}
.dk-k{position:relative;text-align:center;padding-top:.2rem}
.dk-ar{font-size:1.45rem!important;line-height:1.8;text-align:center!important;margin-top:.9rem;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:5.2rem}
[data-testid="stHorizontalBlock"]:has([class*="st-key-duan_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-duan_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-duan_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
.cz-metin{direction:rtl;text-align:justify;text-align-last:center;line-height:2.5;padding:.9rem .8rem;border:1px solid rgba(184,150,62,.45);border-radius:18px;background:linear-gradient(165deg,rgba(27,127,90,.05),rgba(184,150,62,.08));margin:.5rem 0}
.cz-sure{text-align:center;font-weight:800;color:#1b7f5a;border:1px solid rgba(184,150,62,.6);border-radius:12px;padding:.2rem .5rem;margin:.6rem 0;background:rgba(184,150,62,.12)}
.cz-sure small{font-weight:600;opacity:.8;font-size:.8rem}
.cz-bes{text-align:center;font-size:.9em;margin-bottom:.3rem}
.cz-no{color:#b8963e;font-size:.8em;white-space:nowrap}
[data-testid="stHorizontalBlock"]:has([class*="st-key-cz_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.5rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-cz_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-cz_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_sr"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_sr"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_sr"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-kart_sr"]{--c:#b8963e;padding:.7rem .5rem!important;border:1px solid rgba(184,150,62,.45)!important;border-radius:18px!important;background:linear-gradient(165deg,rgba(27,127,90,.10),rgba(184,150,62,.12))!important;margin-bottom:.35rem}
.sr-ar{font-size:2rem!important;line-height:1.7;text-align:center!important;margin-top:.9rem}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_hm"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.4rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_hm"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_hm"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-kart_hm"]{--c:#1b7f5a;padding:0!important;border:1.5px solid rgba(27,127,90,.55)!important;border-radius:14px!important;background:rgba(128,128,128,.08)!important;overflow:hidden;min-height:0;margin-bottom:.3rem}
.hm-k{position:relative;height:3.6rem;display:flex;flex-direction:column;align-items:center;justify-content:center;background:linear-gradient(to top,rgba(27,127,90,.78) var(--o),transparent var(--o))}
.hm-k b{font-size:1.15rem;line-height:1}.hm-k small{font-size:.66rem;font-weight:700;opacity:.85}
.hm-ok{background:#1b7f5a;color:#fff}
.hm-buyuk{position:relative;margin:.4rem auto 1rem;width:9rem;height:9rem;border-radius:26px;border:3px solid #1b7f5a;overflow:hidden;display:flex;flex-direction:column;align-items:center;justify-content:center;background:linear-gradient(to top,rgba(27,127,90,.8) var(--o),rgba(128,128,128,.08) var(--o))}
.hm-buyuk b{font-size:2.6rem;line-height:1}.hm-buyuk span{font-weight:800}
[data-testid="stHorizontalBlock"]:has([class*="st-key-zh_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.5rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-zh_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-zh_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-zh_"] button{min-height:2.6rem;font-weight:700;border-radius:14px}
</style>
"""

# ======================================================================
# Tavaf / Sa'y şavt takibi, Namaz Tesbihatı, Kıssalar, Kur'an'ı Anlıyorum
# ======================================================================
def _anl_modul():
    import importlib.util
    spec = importlib.util.spec_from_file_location("anliyorum_sahne", Path(__file__).parent / "anliyorum_sahne.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def anliyorum_gorsel(n: int, emojiler: str, baslik: str) -> str:
    """Cüzün konusuna uygun, düz çizimli SVG sahne (anliyorum_sahne.py)."""
    return _anl_modul().sahne_svg(n, baslik)


def anliyorum_sayfa(n: int) -> str:
    """Çocuk kitabı tarzı resimli cüz sayfası (yazılar resmin içinde)."""
    no, kapsam, baslik, emo, konular, mesaj, ayet, dusun = d.ANLIYORUM[n - 1]
    k = _kuran_metni()
    bas = (CUZLER[n - 1][2], CUZLER[n - 1][3])
    bit = (CUZLER[n][2], CUZLER[n][3]) if n < 30 else (115, 1)
    say = med = 0
    for sn in range(1, 115):
        for an in range(1, len(k["ay"][sn - 1]) + 1):
            if bas <= (sn, an) < bit:
                say += 1
                med += (k.get("tp") or ["k"] * 114)[sn - 1] == "m"
    vahiy = "MEDİNE" if med > say * 0.6 else "MEKKE" if med < say * 0.4 else "MEKKE VE MEDİNE"
    return _anl_modul().sayfa_html(n, baslik, kapsam, f"{CUZLER[n - 1][1]} {CUZLER[n - 1][3]}. ayet", mesaj, konular, ayet, dusun, emo, say, vahiy)


def _savt_paneli(anahtar: str, savtlar: list, dualar: list, yol: bool):
    tamam = int(get_prog(f"umre_{anahtar}_savt", 0) or 0)
    st.progress(tamam / 7, text=f"{tamam}/7 şavt tamamlandı")
    kutu = f"savt_sec_{anahtar}"
    st.session_state.setdefault(kutu, min(tamam + 1, 7))
    secim = st.radio("Şavt seçin", list(range(1, 8)), horizontal=True, key=kutu, format_func=lambda i: f"{i}. şavt")
    s = savtlar[secim - 1]
    st.markdown(f"#### {s['ad']}" + (f" · {s['yol']}" if yol else ""))
    st.info(s["not"])
    for i in s["dualar"]:
        dua_block(*dualar[i])

    def bitir():
        set_prog(f"umre_{anahtar}_savt", max(tamam, secim))
        st.session_state[kutu] = min(secim + 1, 7)

    def sifirla():
        set_prog(f"umre_{anahtar}_savt", 0)
        st.session_state[kutu] = 1

    c1, c2 = st.columns([3, 1])
    c1.button(f"✓ {secim}. şavtı tamamladım", key=f"savt_bitir_{anahtar}", on_click=bitir, type="primary", use_container_width=True)
    c2.button("Sıfırla", key=f"savt_sifirla_{anahtar}", on_click=sifirla, use_container_width=True)


def render_tesbihat():
    st.title("🧎 Namaz Tesbihatı")
    st.caption("Farz namazlardan sonra yaygın olarak okunan sıra. Okunuşlar yaklaşıktır.")
    st.info(d.TESBIHAT_NOT)
    yapilan = 0
    for i, a in enumerate(d.TESBIHAT):
        with st.container(border=True):
            adet = f" · {a['adet']} defa" if a["adet"] > 1 else ""
            st.markdown(f"**{i + 1}. {a['ad']}**{adet}")
            if a["ar"]:
                arabic(a["ar"], 1.7)
                ok = a["ok"]
                st.markdown(f"*Okunuşu:* {ok}")
                st.markdown(f"*Anlamı:* {a['an']}")
            if a["not"]:
                st.caption(a["not"])
            if st.checkbox("Okudum", key=f"tesb_{i}"):
                yapilan += 1
    st.progress(yapilan / len(d.TESBIHAT), text=f"{yapilan}/{len(d.TESBIHAT)} adım")
    st.caption("Sayaç için Günlük Zikir bölümündeki zikirmatiği kullanabilirsiniz.")


def _kissa_ac(kid):
    st.session_state["kissa_ac"] = kid


def render_kissalar():
    st.title("📚 Kıssalar ve Hikâyeler")
    kid = st.session_state.get("kissa_ac")
    sec = next((k for k in d.KISSALAR if k["id"] == kid), None)
    if sec:
        st.button("◀ Tüm kıssalar", key="kissa_geri", on_click=_kissa_ac, args=(None,))
        st.subheader(f"{sec['emoji']} {sec['ad']}")
        st.caption(sec["kaynak"])
        for p in sec["ozet"]:
            st.write(p)
        st.markdown("**Dersler**")
        for ders in sec["dersler"]:
            st.markdown(f"- {ders}")
        return
    st.caption("Kısa özetlerdir. Ayrıntılar için sûrenin kendisini ve güvenilir tefsir ve siyer kitaplarını okuyun.")
    t1, t2 = st.tabs(["Sûrelerin kıssaları", "Dinî hikâyeler"])
    for tab, tur in ((t1, "sure"), (t2, "dini")):
        with tab:
            liste = [k for k in d.KISSALAR if k["tur"] == tur]
            for r in range(0, len(liste), 2):
                with st.container(key=f"srrow_k{tur}{r}"):
                    for kol, k in zip(st.columns(2), liste[r:r + 2]):
                        with kol:
                            with st.container(key=f"kart_sr_{k['id']}"):
                                st.markdown(
                                    f'<div class="dk-k"><div class="sr-ar" style="margin-top:.2rem">{k["emoji"]}</div>'
                                    f'<div class="es-ok-ad">{k["ad"]}</div><div class="es-an">{k["kaynak"]}</div></div>',
                                    unsafe_allow_html=True)
                                st.button("Aç", key=f"git_sr_{k['id']}", on_click=_kissa_ac, args=(k["id"],))


def _anl_ac(n: int):
    st.session_state["anl_cuz"] = n


def render_anliyorum():
    st.title("💡 Kur'an'ı Anlıyorum")
    anladim = set(get_prog("anliyorum", []))
    n = st.session_state.get("anl_cuz")

    if not n:
        st.caption("30 cüzün ana konuları. Bir cüzü seçin, görseli ve özetiyle anlayın.")
        st.progress(len(anladim) / 30, text=f"{len(anladim)}/30 cüz anlaşıldı")
        css = "".join(
            f".st-key-kart_cz{c[0]}{{--c:hsl({((c[0] - 1) * 12 + 150) % 360},55%,38%)}}" for c in d.ANLIYORUM
        )
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
        for i in range(0, 30, 3):
            cols = st.columns(3)
            for col, c in zip(cols, d.ANLIYORUM[i:i + 3]):
                no, _, baslik, emo = c[0], c[1], c[2], c[3]
                tik = " ✓" if no in anladim else ""
                with col, st.container(key=f"kart_cz{no}"):
                    st.markdown(
                        f'<div class="kt"><div class="kt-ic">{no}</div>'
                        f'<div class="kt-b"><div class="kt-t">{no}. Cüz{tik}</div><div class="kt-d">{baslik}</div></div>'
                        '<div class="kt-go">›</div></div>',
                        unsafe_allow_html=True,
                    )
                    st.button(f"{no}. Cüz", key=f"git_cz{no}", on_click=_anl_ac, args=(no,))
        return

    no, kapsam, baslik, emo, konular, mesaj, ayet, dusun = d.ANLIYORUM[n - 1]
    _, sure_ad, _, ayet_no = CUZLER[n - 1]
    st.markdown(anliyorum_sayfa(n), unsafe_allow_html=True)

    isaretli = st.checkbox("Bu cüzü anladım", value=n in anladim, key=f"anl_ok_{n}")
    if isaretli != (n in anladim):
        (anladim.add if isaretli else anladim.discard)(n)
        set_prog("anliyorum", sorted(anladim))
        st.rerun()
    c1, c2, c3 = st.columns(3)
    c1.button("← Önceki cüz", on_click=_anl_ac, args=(n - 1,), disabled=n == 1, key="anl_onc", use_container_width=True)
    c2.button("Cüz listesi", on_click=lambda: st.session_state.pop("anl_cuz", None), key="anl_liste", use_container_width=True)
    c3.button("Sonraki cüz →", on_click=_anl_ac, args=(n + 1,), disabled=n == 30, key="anl_snr", use_container_width=True)


def _ongun_isaret(anahtar: str):
    kayit = set(get_prog("ongun_gorev", []))
    if st.session_state.get(f"og_{anahtar}"):
        kayit.add(anahtar)
    else:
        kayit.discard(anahtar)
    set_prog("ongun_gorev", sorted(kayit))


def _ongun_icerik():
    st.caption(ONGUN_NOT)
    tamam = set(_ey_prog().get("tamam", []))
    kayit = set(get_prog("ongun_gorev", []))
    def _gun_asama(g):
        return [a for a in g["asamalar"] if a not in EB_ATLA]

    def _gun_bitti(i, g):
        as_ = _gun_asama(g)
        if as_:
            return all(a in tamam for a in as_)
        return all(f"{i}_{j}" in kayit for j in range(len(g["gorevler"])))

    bitti = [_gun_bitti(i, g) for i, g in enumerate(ONGUN)]
    simdi = next((i for i, b in enumerate(bitti) if not b), None)
    st.progress(sum(bitti) / len(ONGUN), text=f"{sum(bitti)}/{len(ONGUN)} gün tamamlandı")
    if simdi is None:
        st.success("Elifba'yı bitirdin, Allah kabul etsin! Şimdi Kur'an Cüzler ve Kısa Sûreler bölümleriyle devam edebilirsin.")
    else:
        st.info(f"Bugünkü hedef: **{simdi + 1}. gün**. Günün aşamalarını (veya görevlerini) bitirince gün tamamlanır.")
    for i, g in enumerate(ONGUN):
        isaret = "✓" if bitti[i] else ("▶" if i == simdi else "○")
        with st.expander(f"{isaret} {i + 1}. Gün · {g['baslik']}", expanded=i == simdi):
            st.write(g["hedef"])
            if _gun_asama(g):
                st.markdown("**Aşamalar**")
            else:
                st.info("Bu gün kitabın ilk sayfalarıyla (harfler ve yazılışlar) çalışılır. Görevleri işaretleyince gün tamamlanır.")
            ilk_acik = None
            for a in _gun_asama(g):
                ad = EY_ASAMALAR[a]["ad"]
                st.markdown(f"{'✅' if a in tamam else '⬜'} {a + 1}. {ad}")
                if a not in tamam and ilk_acik is None:
                    ilk_acik = a
            if ilk_acik is not None:
                st.button(f"Aşamaya git ▶ ({ilk_acik + 1}. {EY_ASAMALAR[ilk_acik]['ad']})", key=f"og_git_{i}", on_click=_ongun_git, args=(ilk_acik,), type="primary")
            st.markdown("**Günün görevleri**")
            for j, gorev in enumerate(g["gorevler"]):
                k = f"{i}_{j}"
                st.checkbox(gorev, value=k in kayit, key=f"og_{k}", on_change=_ongun_isaret, args=(k,))


KITAP_CSS = """
.ktp{border:3px double #b8963e;border-radius:8px;padding:.7rem .55rem .6rem;margin:.5rem 0 .8rem;background:rgba(184,150,62,.05)}
.ktp-b{background:#9c7f45;color:#fff;font-weight:800;text-align:center;padding:.45rem .5rem;border-radius:6px;border:2px solid #e3d2a0;font-size:.85rem;letter-spacing:.02em;line-height:1.35;margin:0 0 .6rem}
.ktp-p{font-size:.85rem;line-height:1.5;margin:.2rem 0 .6rem;padding:.35rem 0;border-top:1px solid rgba(184,150,62,.5);border-bottom:1px solid rgba(184,150,62,.5)}
.ktp-g{display:grid;gap:6px;direction:rtl}
.ktp-c{min-width:0;border:1.5px solid #cbb27a;border-radius:6px;text-align:center;padding:.3rem .1rem;display:flex;flex-direction:column;align-items:center;justify-content:center;background:rgba(203,178,122,.07)}
.ktp-c .ar{font-size:calc(var(--az,1) * var(--f,1.6rem));line-height:1.7;text-align:center;direction:rtl;white-space:var(--w,normal)}
.ktp-hd{font-weight:700;font-size:.8rem;color:#9c7f45}
.ktp-o{font-size:.7rem;opacity:.75;direction:ltr;line-height:1.2}
.ktp-ad{font-size:.7rem;opacity:.7;direction:ltr;line-height:1.1}
.ktp-r{color:#d1432f}
.ktp-s{display:flex;align-items:center;justify-content:center;gap:.25rem;direction:rtl;flex-wrap:wrap;font-size:.8rem;margin:.2rem 0 .5rem}
.ktp-x{min-width:0;border:1.5px solid #cbb27a;border-radius:20px;padding:.05rem .45rem;background:rgba(203,178,122,.07)}
.ktp-x.on{background:#b8963e;color:#fff}
.ktp-x .ar{font-size:calc(var(--az,1) * 1.2rem);line-height:1.6}
.ktp-n{font-size:.72rem;opacity:.75;margin-top:.5rem;font-style:italic}
"""

_KT_HRK = ("َ", "ِ", "ُ")


def _kt_kirmizi(harf: str) -> str:
    return f'<span class="ktp-r">{harf}</span>' if harf in KITAP_KALIN else harf


def _kt_vurgu(kelime: str, idx: int) -> str:
    return kelime[:idx] + f'<span class="ktp-r">{kelime[idx]}</span>' + kelime[idx + 1:]


def _kt_hucre(ar: str, alt: str = "", kirmizi: bool = False) -> str:
    sinif = ' ktp-r' if kirmizi else ""
    a = f'<div class="ktp-o">{alt}</div>' if alt else ""
    return f'<div class="ktp-c"><span class="ar{sinif}">{ar}</span>{a}</div>'


def _kt_sayfa(baslik: str, govde: str, giris: str = "", not_: str = "") -> str:
    g = f'<div class="ktp-p">{giris}</div>' if giris else ""
    n = f'<div class="ktp-n">{not_}</div>' if not_ else ""
    return f'<div class="ktp"><div class="ktp-b">{baslik}</div>{g}{govde}{n}</div>'


def _kt_izgara(hucreler, sutun=4, boy="1.6rem") -> str:
    return f'<div class="ktp-g" style="grid-template-columns:repeat({sutun},minmax(0,1fr));--f:{boy};--w:{"nowrap" if sutun == 4 and float(boy[:-3]) < 1.4 else "normal"}">{"".join(hucreler)}</div>'


def kitap_sayfalari():
    """Elif-Ba Kitabı sayfaları: [(başlık, hazır HTML)]. Çevrimiçi ve çevrimdışı sürüm aynı HTML'yi kullanır."""
    ad = {h[0]: h[1] for h in HARFLER}
    kalin = {h[0]: h[3] for h in HARFLER}
    harf_ses = {h[0]: h[2] for h in HARFLER}
    sayfalar = []

    def ekle(baslik, banner, govde, giris="", not_=""):
        sayfalar.append((baslik, _kt_sayfa(banner, govde, giris, not_)))

    def kelime_sayfalari(baslik, liste, boy="1.5rem", giris=""):
        for i in range(0, len(liste), 24):
            parca = liste[i:i + 24]
            sayi = f" ({i // 24 + 1}/{(len(liste) + 23) // 24})" if len(liste) > 24 else ""
            ekle(baslik + sayi, "ALIŞTIRMALAR", _kt_izgara([_kt_hucre(a, o) for a, o in parca], 4, boy), giris if i == 0 else "")

    # 1. Konu: harfler
    hc = [f'<div class="ktp-c"><span class="ar{" ktp-r" if h in KITAP_KALIN else ""}">{h}</span><div class="ktp-ad">{ad[h]}</div></div>' for h in KITAP_SIRA]
    ekle("1. Konu: Harfler", "1. KONU:<br>HARFLER", _kt_izgara(hc, 4, "2.2rem"),
         not_="Not: Lâm (ل) ve elif (ا) harflerinden oluşan lâm-elif (لا) müstakil bir harf olmadığı için harfler içinde kullanılmamıştır. Kırmızı harfler kalın (kalın okunan) harflerdir.")
    # 2. Konu: başta, ortada, sonda (3 sayfa)
    giris = ("Tablonun sağ ilk sütununda harflerin şekilleri, diğer sütunlarda harflerin kelime içindeki yazılışları yer alır. "
             "Harfin başta, ortada ve sonda yazılışı kelime üzerinde ve öğreticinin rehberliğinde çalışılmalıdır.")
    for i, grup in enumerate([KITAP_SIRA[0:10], KITAP_SIRA[10:19], KITAP_SIRA[19:28]]):
        hc = [f'<div class="ktp-c ktp-hd">{t}</div>' for t in ("Harfler", "Başta", "Ortada", "Sonda")]
        for h in grup:
            b, o, s = KITAP_YAZILIS[h]
            ob, oo, os_ = KITAP_YAZILIS_OK[h]
            hc += [_kt_hucre(h, ad[h]), _kt_hucre(_kt_vurgu(b, 0), ob), _kt_hucre(_kt_vurgu(o, 1 + o[1:-1].index(h)), oo), _kt_hucre(_kt_vurgu(s, len(s) - 1), os_)]
        ekle(f"2. Konu: Yazılışlar ({i + 1}/3)", "2. KONU:<br>HARFLERİN KELİME İÇİNDE YAZILIŞLARI", _kt_izgara(hc, 4, "1.7rem"), giris if i == 0 else "")
    # 3. Konu: harekeler
    def _sesler(h):
        c = "" if h == "ا" else harf_ses[h]
        v = ("a", "ı", "u") if kalin[h] else ("e", "i", "u")
        return v, c

    hc = []
    for h in KITAP_SIRA:
        v, c = _sesler(h)
        hc.append(_kt_hucre(" ".join(h + x for x in _KT_HRK), " ".join(c + x for x in v), h in KITAP_KALIN))
    ekle("3. Konu: Harekeler", "3. KONU:<br>HAREKELER", _kt_izgara(hc, 4, "1.25rem"),
         "Harflerin okunmasını sağlayan işaretlere hareke denir. Bunlar <b>fetha (üstün)</b>, <b>kesra (esre)</b> ve <b>damme (ötre)</b> olarak isimlendirilir.")
    kelime_sayfalari("Alıştırmalar (harekeli kelimeler)", KITAP_ALISTIRMA1 + KITAP_ALISTIRMA1B)
    ekle("Alıştırmalar (hece birleştirme)", "ALIŞTIRMALAR", _kt_izgara([_kt_hucre(a, o) for a, _, o in KITAP_HECE], 4, "1.7rem"),
         "Harekeli iki harfi yan yana okuyarak birleştir.")
    # 4. Konu: cezm
    hc = []
    for h in KITAP_SIRA[1:]:
        v, c = _sesler(h)
        hc.append(_kt_hucre(" ".join("ا" + x + h + "ْ" for x in _KT_HRK), " ".join(x + c for x in v), h in KITAP_KALIN))
    hc.append('<div class="ktp-c"><span class="ar" style="--f:1.6rem">✦</span></div>')
    ekle("4. Konu: Cezm", "4. KONU:<br>CEZM", _kt_izgara(hc, 4, "1.15rem"),
         "<b>Cezm</b> (sükûn), üzerinde bulunduğu harfi kendinden önceki harfin harekesiyle birleştirir. Cezimli harf okunurken hareke sesi vermemeye dikkat edilir.")
    kelime_sayfalari("Alıştırmalar (cezm)", KITAP_ALISTIRMA2 + KITAP_ALISTIRMA2B)
    # 5. Konu: şedde
    sema = ('<div class="ktp-s"><span class="ktp-x"><span class="ar">اِنْ</span></span>→<span class="ktp-x"><span class="ar">نَ</span></span>→<span class="ktp-x on"><span class="ar">اِنَّ</span></span>'
            '<span style="width:.2rem"></span><span class="ktp-x"><span class="ar">ثُمْ</span></span>→<span class="ktp-x"><span class="ar">مَ</span></span>→<span class="ktp-x on"><span class="ar">ثُمَّ</span></span></div>')
    hc = []
    for h in KITAP_SIRA[1:]:
        v, c = _sesler(h)
        hc.append(_kt_hucre(" ".join("ا" + x + h + "ّ" + x for x in _KT_HRK), " ".join(a + c + c + a for a in v), h in KITAP_KALIN))
    hc.append('<div class="ktp-c"><span class="ar" style="--f:1.6rem">✦</span></div>')
    ekle("5. Konu: Şedde", "5. KONU:<br>ŞEDDE", sema + _kt_izgara(hc, 4, "0.95rem"),
         "<b>Şedde</b>, üzerinde bulunduğu harfi bir önceki harfle birleştirir ve harekesiyle tekrar okutur (harf iki kez okunur gibi olur).")
    kelime_sayfalari("Alıştırmalar (şedde)", KITAP_ALISTIRMA3 + KITAP_ALISTIRMA3B)
    # 6. Konu: med harfleri
    hc = []
    for h in KITAP_SIRA[1:]:
        c = harf_ses[h]
        hc.append(_kt_hucre(" ".join(h + x + m for x, m in zip(_KT_HRK, "ايو")), f"{c}â {c}î {c}û", h in KITAP_KALIN))
    ekle("6. Konu: Med harfleri", "6. KONU:<br>MED HARFLERİ", _kt_izgara(hc, 3, "1.3rem"),
         "Üstünden sonra sakin <b>elif</b> (ـَا), esreden sonra sakin <b>ye</b> (ـِي) ve ötreden sonra sakin <b>vav</b> (ـُو) gelirse ses uzatılır. Bu harflere med harfleri denir. Uzatma yaklaşık iki elif (iki hece) süresi kadardır.")
    kelime_sayfalari("Alıştırmalar (med)", KITAP_MED)
    ekle("Alıştırmalar (hançer elif)", "ALIŞTIRMALAR", _kt_izgara([_kt_hucre(a, o) for a, o in KITAP_HANCER], 4, "1.5rem"),
         "Harfin üstündeki küçük dik çizgi (ٰ) <b>hançer elif</b> (mini elif) denir ve o harfi elif gibi uzatır.")
    # 7. Konu: tenvin
    hc = []
    for h in KITAP_SIRA[1:]:
        c = harf_ses[h]
        a = "a" if kalin[h] else "e"
        i = "ı" if kalin[h] else "i"
        hc.append(_kt_hucre(" ".join(h + x for x in ("ً", "ٍ", "ٌ")), f"{c}{a}n {c}{i}n {c}un", h in KITAP_KALIN))
    ekle("7. Konu: Tenvin", "7. KONU:<br>TENVİN", _kt_izgara(hc, 3, "1.3rem"),
         "Kelimenin sonunda çift üstün (ـً), çift esre (ـٍ) ve çift ötre (ـٌ) bulunursa harf sonuna \"n\" sesi eklenerek okunur. Bunlara <b>tenvin</b> denir.")
    kelime_sayfalari("Alıştırmalar (tenvin)", KITAP_TENVIN)
    # 8. Konu: elif-lâm
    ekle("8. Konu: Elif-lâm (kamerî)", "8. KONU:<br>ELİF-LÂM (KAMERÎ HARFLER)", _kt_izgara([_kt_hucre(a, o) for a, o in KITAP_KAMERI], 4, "1.4rem"),
         "Kelimenin başındaki <b>ال</b> (elif-lâm) belirlilik takısıdır. Ardından şu 14 harften biri (ا ب ج ح خ ع غ ف ق ك م ه و ي) gelirse lâm <b>okunur</b>. Bunlara <b>kamerî</b> (ay) harfleri denir.")
    ekle("8. Konu: Elif-lâm (şemsî)", "8. KONU:<br>ELİF-LÂM (ŞEMSÎ HARFLER)", _kt_izgara([_kt_hucre(a, o) for a, o in KITAP_SEMSI], 4, "1.4rem"),
         "Ardından şu 14 harften biri (ت ث د ذ ر ز س ش ص ض ط ظ ل ن) gelirse lâm <b>okunmaz</b>, o harf şeddeli okunur. Bunlara <b>şemsî</b> (güneş) harfleri denir.")
    # 9. Konu: hemze ve tâ-i merbûta
    hc = [_kt_hucre(a, o) for a, o in KITAP_HEMZE + KITAP_TA]
    ekle("9. Konu: Hemze ve tâ-i merbûta", "9. KONU:<br>HEMZE VE TÂ-İ MERBÛTA", _kt_izgara(hc, 2, "1.6rem"),
         "<b>Hemze</b> (ء) kısa bir kesme sesidir; elif (أ إ), vav (ؤ), ye (ئ) üzerinde veya satır üzerinde yazılabilir. Kelime sonundaki yuvarlak <b>tâ</b> (ة) okuyarak devam edilirken \"t\", durunca \"h\" okunur.")
    # 10. Konu: vakıf
    hc = []
    for vasl, vakif, ok in KITAP_VAKIF:
        hc.append(f'<div class="ktp-c"><span class="ar" style="font-size:calc(var(--az,1) * 1rem);opacity:.65">{vasl}</span><span class="ar">{vakif}</span><div class="ktp-o">{ok}</div></div>')
    ekle("10. Konu: Vakıf (durma)", "10. KONU:<br>VAKIF (DURMA)", _kt_izgara(hc, 2, "1.7rem"),
         "Kelimede durulduğunda son harekeler okunmaz, kelime sakin biter. Ötre ve esre tenvin hareke gibi düşer, <b>üstün tenvin</b> ise uzatılarak (â) okunur, yuvarlak tâ (ة) \"h\" olur. Üstte okuyarak devam hâli, altta durma hâli.")
    # Harfleri birleştirme
    hc = []
    for ar, ok, an in EY_KELIME["birlesik"]:
        h = _ey_harfleri(ar)
        hc.append(f'<div class="ktp-c"><span class="ar" style="font-size:calc(var(--az,1) * 1.1rem);opacity:.7">{" ".join(h)}</span>'
                  f'<span class="ar">{"".join(h)}</span><div class="ktp-o">{ok}</div></div>')
    ekle("Alıştırmalar (harfleri birleştirme)", "ALIŞTIRMALAR", _kt_izgara(hc, 2, "1.8rem"),
         "Ayrı yazılmış harfler yan yana gelince kelime olur. Üstte ayrı harfler, altta birleşmiş hâli var.")
    # Örnek ayetler
    hc = []
    for sad, satirlar in EY_SURELER:
        for i, ar in enumerate(satirlar):
            hc.append(f'<div class="ktp-c"><span class="ar">{ar}</span><div class="ktp-o">{okunus_c(ar, KITAP_SURE_NO[sad], i + 1)}</div><div class="ktp-ad">{sad}</div></div>')
    ekle("Örnek ayetler", "ÖRNEK AYETLER SAYFASI", _kt_izgara(hc, 2, "1.5rem"),
         "Öğrendiklerinle kısa sûrelerden örnekleri oku. Okunuşlar yardımcıdır, asıl okuma Arapçadan yapılmalıdır.")
    return sayfalar


# anahtar: (simge, başlık, açıklama, işlev adı). Sıra, kenar çubuğu menüsünün de sırasıdır.
KARTLAR = {
    "elifba": ("🔤", "Elifba", "Diyanet kitabının sırasıyla 25 sayfa", "render_elifba"),
    "cuzler": ("📖", "Kur'an Cüzler", "30 cüz, okunuş, meal ve dinleme", "render_cuzler"),
    "tecvid": ("🎓", "Tecvid Dersleri", "Med, nun sâkin, kalkale ve test", "render_tecvid"),
    "anliyorum": ("💡", "Kur'an'ı Anlıyorum", "30 cüzün konuları, görsel ve özet", "render_anliyorum"),
    "kissalar": ("📚", "Kıssalar ve Hikâyeler", "Sûre kıssaları, dinî hikâyeler", "render_kissalar"),
    "sureler": ("🌙", "Kısa Sûreler", "Ezber için sûre, meal ve ses", "render_sureler"),
    "hatim": ("✅", "Hatim Takibi", "Okunan cüzleri işaretle", "render_hatim"),
    "namaz": ("🕌", "Namaz Vakitleri", "81 il için günlük vakitler", "render_namaz"),
    "tesbihat": ("🧎", "Namaz Tesbihatı", "Namazdan sonra okunacaklar", "render_tesbihat"),
    "esma": ("✨", "Esmâ-ül Hüsnâ", "99 isim, kartlar ve test", "render_esma"),
    "zikir": ("📿", "Günlük Zikir", "Zikirmatik ve günlük hedefler", "render_zikir"),
    "dualar": ("🤲", "Günlük Dualar", "Arapça, okunuş ve anlam", "render_dualar"),
    "kible": ("🧭", "Kıble Yönü", "Şehrinize göre kıble açısı", "render_kible"),
    "umre": ("🕋", "Umre", "Tavaf ve sa'y, şavt şavt dualar", "render_umre"),
    "mekke": ("🌇", "Mekke Gezi Rehberi", "Gezilecek yerler ve harita", "render_mekke"),
    "medine": ("🌴", "Medine Gezi Rehberi", "Ziyaret yerleri ve harita", "render_medine"),
}

# (bölüm adı, renk, kart anahtarları)
GRUPLAR = [
    ("Kur'an öğren", "#1b7f5a", ["elifba", "cuzler", "anliyorum", "kissalar", "tecvid", "sureler", "hatim"]),
    ("Günlük ibadet", "#2b70c9", ["namaz", "tesbihat", "esma", "zikir", "dualar", "kible"]),
    ("Umre ve kutsal şehirler", "#b8860b", ["umre", "mekke", "medine"]),
]


def _git(sayfa):
    kaydet_bulut()
    ss = st.session_state
    if ss.get("sayfa", "ana") != sayfa:
        ss["onceki"] = ss.get("sayfa", "ana")
    ss.sayfa = sayfa


def _gezinti(anahtar):
    """Sayfanın üstünde ve altında: Ana sayfa ve önceki sayfaya dön düğmeleri."""
    onceki = st.session_state.get("onceki", "ana")
    if onceki not in KARTLAR or onceki == st.session_state.get("sayfa"):
        onceki = "ana"
    c1, c2, _ = st.columns([1, 1, 2])
    if onceki != "ana":
        c1.button(f"← {KARTLAR[onceki][1]}", key=f"nav_geri_{anahtar}", on_click=_git, args=(onceki,), use_container_width=True, help="Önceki sayfa")
    c2.button("🏠 Ana sayfa", key=f"nav_ana_{anahtar}", on_click=_git, args=("ana",), use_container_width=True)


def _ozet():
    hatim = len(get_prog("hatim", []))
    esma = len(get_prog("esma_ezber", []))
    zikir = sum(get_prog("zikir", {}).get(today(), {}).values())
    sure = len(get_prog("ezber", []))
    kutular = [
        ("Hatim", f"{hatim}/30", "cüz okundu"),
        ("Ezber esma", f"{esma}/99", "isim"),
        ("Bugünkü zikir", str(zikir), "adet"),
        ("Ezber sûre", str(sure), "sûre"),
    ]
    st.markdown(
        '<div class="oz">' + "".join(f'<div class="oz-k"><span>{a}</span><b>{b}</b><small>{c}</small></div>' for a, b, c in kutular) + "</div>",
        unsafe_allow_html=True,
    )


def ana_sayfa():
    renk_css = "".join(f".st-key-kart_{k}{{--c:{renk}}}" for _, renk, anahtarlar in GRUPLAR for k in anahtarlar)
    st.markdown(f"<style>{renk_css}</style>", unsafe_allow_html=True)
    st.markdown(
        '<div class="hero"><h1>Kur\'an Öğreniyorum</h1>'
        "<p>Elifbadan hatme, namaz vakitlerinden umre rehberine tek yerde.</p></div>",
        unsafe_allow_html=True,
    )
    _ozet()
    for ad, renk, anahtarlar in GRUPLAR:
        st.markdown(f'<div class="grup" style="--c:{renk}"><i></i>{ad}</div>', unsafe_allow_html=True)
        for i in range(0, len(anahtarlar), 3):
            cols = st.columns(3)
            for col, k in zip(cols, anahtarlar[i:i + 3]):
                simge, baslik, aciklama, _ = KARTLAR[k]
                with col, st.container(key=f"kart_{k}"):
                    st.markdown(
                        f'<div class="kt"><div class="kt-ic">{simge}</div>'
                        f'<div class="kt-b"><div class="kt-t">{baslik}</div><div class="kt-d">{aciklama}</div></div>'
                        '<div class="kt-go">›</div></div>',
                        unsafe_allow_html=True,
                    )
                    st.button(baslik, key=f"git_{k}", on_click=_git, args=(k,))


def kayit_paneli():
    ss = st.session_state
    ss.setdefault("profil", "ben")
    st.text_input("Profil adı", key="profil", help="Harf, rakam, - ve _ kullanın. Her profilin ilerlemesi ayrı tutulur. Şifre değildir.")
    _yukle()
    durum = ss.get("_prog_durum")
    if durum == "bulut":
        st.caption("☁️ İlerleme GitHub'a kaydediliyor.")
        if ss.get("_prog_kirli"):
            st.button("☁️ Şimdi kaydet", on_click=kaydet_bulut, use_container_width=True)
        if ss.get("_prog_yaz_hata"):
            st.warning("GitHub'a yazılamadı: " + ss["_prog_yaz_hata"])
    elif durum == "hata":
        st.warning("GitHub'a bağlanılamadı, bu oturumda yalnızca yerel kayıt var. " + ss.get("_prog_hata", ""))
        if st.button("Yeniden dene", use_container_width=True):
            ss.pop("_prog_profil", None)
            st.rerun()
    else:
        st.caption("💾 İlerleme yalnızca yerel dosyaya kaydediliyor. Kalıcı kayıt için README'deki GitHub ayarını yapın.")


UYGULAMA_ADI = "Kur'an"

# Ana ekrana eklenince ve sekmede görünen ad ile simgeyi ayarlar (tarayıcı ve telefon için).
_ADI_JS = """
<script>
try {
  const AD = "Kur'an";
  const d = window.parent.document;
  d.title = AD;
  const meta = (n, c) => { let e = d.querySelector('meta[name="' + n + '"]'); if (!e) { e = d.createElement('meta'); e.name = n; d.head.appendChild(e); } e.content = c; };
  meta('application-name', AD);
  meta('apple-mobile-web-app-title', AD);
  meta('apple-mobile-web-app-capable', 'yes');
  meta('mobile-web-app-capable', 'yes');
  meta('theme-color', '#1b7f5a');
  const c = document.createElement('canvas'); c.width = c.height = 192;
  const x = c.getContext('2d');
  const g = x.createLinearGradient(0, 0, 192, 192); g.addColorStop(0, '#0f5c3f'); g.addColorStop(1, '#2a9a72');
  x.fillStyle = g; x.fillRect(0, 0, 192, 192);
  x.fillStyle = '#ffffff'; x.textAlign = 'center'; x.textBaseline = 'middle';
  x.font = 'bold 62px "Amiri","Noto Naskh Arabic","Traditional Arabic",serif';
  x.fillText('القرآن', 96, 100);
  const url = c.toDataURL('image/png');
  for (const rel of ['icon', 'apple-touch-icon']) {
    let l = d.querySelector('link[rel="' + rel + '"]');
    if (!l) { l = d.createElement('link'); l.rel = rel; d.head.appendChild(l); }
    l.href = url;
  }
} catch (e) {}
</script>
"""


def _uygulama_adi():
    try:
        import streamlit.components.v1 as components

        components.html(_ADI_JS, height=0)
    except Exception:
        pass


def main(islevler: dict):
    st.set_page_config(page_title=UYGULAMA_ADI, page_icon="📖", layout="wide")
    st.markdown(CSS + "<style>" + KITAP_CSS + "</style>", unsafe_allow_html=True)
    st.session_state.setdefault("sayfa", "ana")

    with st.sidebar:
        st.markdown(f"### 📖 {UYGULAMA_ADI}")
        st.button("🏠 Ana Sayfa", on_click=_git, args=("ana",), use_container_width=True)
        for k, (simge, baslik, _, _) in KARTLAR.items():
            st.button(
                f"{simge} {baslik}", key=f"menu_{k}", on_click=_git, args=(k,), use_container_width=True,
                type="primary" if st.session_state.sayfa == k else "secondary",
            )
        st.divider()
        kayit_paneli()
        _uygulama_adi()
    if st.session_state.get("_prog_kirli") and time.time() - st.session_state.get("_prog_son", 0) > GH_ARALIK:
        kaydet_bulut_arka()

    sayfa = st.session_state.sayfa
    if sayfa == "ana":
        ana_sayfa()
    else:
        _gezinti("ust")
        islevler[KARTLAR[sayfa][3]]()
        st.divider()
        _gezinti("alt")



if __name__ == "__main__" or True:
    main(globals())
