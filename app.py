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
    if key in ("zikir", "hatim_ilerleme", "aktivite"):
        if time.time() - ss.get("_prog_son", 0) >= GH_ARALIK:
            kaydet_bulut_arka()
        return
    kaydet_bulut()


def bugun_tr() -> date:
    """Sunucu UTC'de çalışsa da gün, Türkiye saatine göre değişir."""
    return datetime.now(ZoneInfo("Europe/Istanbul")).date()


def today() -> str:
    return bugun_tr().isoformat()


# ---------- Etkinlik günlüğü (profil istatistikleri) ----------
AK_TURLER = [
    ("kuran", "📖", "Kur'an sayfası"), ("elifba", "🔤", "Elifba sayfası"), ("siyer", "🕌", "Siyer sayfası"),
    ("kissa", "📚", "Kıssa ve hikâye"), ("sahabe", "🌟", "Sahâbe sayfası"), ("dua", "🤲", "Dua"), ("sure", "🌙", "Kısa sûre"), ("tesbihat", "🧎", "Tesbihat adımı"),
]


def _say(x):
    return len(x) if isinstance(x, (list, tuple)) else int(x or 0)


def aktivite_kaydet(tur, kimlik):
    """Bugün açılan benzersiz öğeyi (sayfa, kıssa, dua...) günlüğe yazar. Aynı öğe aynı gün bir kez sayılır."""
    veri = get_prog("aktivite", {})
    gun = veri.setdefault(today(), {})
    liste = gun.setdefault(tur, [])
    if not isinstance(liste, list):
        return
    k = str(kimlik)
    if k in liste:
        return
    liste.append(k)
    sinir = (bugun_tr() - timedelta(days=45)).isoformat()
    for g, v in veri.items():  # eski günler yalnızca sayı olarak saklanır, dosya küçük kalır
        if g < sinir:
            for t in list(v):
                v[t] = _say(v[t])
    set_prog("aktivite", veri)


def aktivite_toplam(bas, bit):
    """[bas, bit] günleri arasında tür başına adet ve zikir toplamı."""
    veri = get_prog("aktivite", {})
    zik = get_prog("zikir", {})
    sonuc = {t[0]: 0 for t in AK_TURLER}
    sonuc["zikir"] = 0
    g = bas
    while g <= bit:
        iso = g.isoformat()
        for t, v in veri.get(iso, {}).items():
            if t in sonuc:
                sonuc[t] += _say(v)
        sonuc["zikir"] += sum(int(x) for x in zik.get(iso, {}).values() if isinstance(x, (int, float)))
        g += timedelta(days=1)
    return sonuc


def aktivite_etkinlik(sonuc):
    return sum(v for k, v in sonuc.items() if k != "zikir")


def aktivite_seri():
    """Üst üste kaç gündür bir şey yapıldı (bugün henüz yapılmadıysa dünden sayılır)."""
    veri = get_prog("aktivite", {})
    zik = get_prog("zikir", {})

    def var(g):
        iso = g.isoformat()
        return any(_say(v) for v in veri.get(iso, {}).values()) or any(zik.get(iso, {}).values())

    g = bugun_tr()
    if not var(g):
        g -= timedelta(days=1)
    n = 0
    while var(g):
        n += 1
        g -= timedelta(days=1)
    return n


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
    {"ad": "Yâ Cemîlü yâ Allah (zikir)", "ar": "يَا جَمِيلُ يَا اللَّهُ", "ok": "Yâ Cemîlü yâ Allah.", "an": "Ey güzel olan, ey Allah! (Allah güzeldir, güzeli sever, hadis: Müslim, Îmân 147)", "adet": 1,
     "not": "İsteğe bağlı zikirdir. Dilediğin kadar tekrar edebilirsin."},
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
         "Mekke'de müşriklerin baskısı arttı; Peygamberimiz (s.a.v.) ashabına önce Habeşistan'a, sonra Medine'ye hicret etmelerini tavsiye etti. Medineli Ensâr, Akabe'de iki kez Peygamberimiz'e bağlılık sözü vermişti. İkinci Akabe Biatı'ndan sonra Müslümanlar, gruplar hâlinde Medine'ye göç etti; Mus'ab b. Umeyr daha önce orada İslâm'ı öğretmişti. Mekke'de neredeyse yalnızca Peygamberimiz, Hz. Ebû Bekir, Hz. Ali ve kimi mazur sahabîler kalmıştı.",
         "Kureyşliler, Peygamberimiz'i etkisiz hâle getirmek için Dârünnedve'de toplandılar. Siyer kaynaklarına göre her kabileden gençlerin birlikte ona saldırması ve kanının kabileler arasında dağılması kararlaştırıldı; böylece Haşimoğulları hepsiyle savaşamayacaktı. Allah bu planı Peygamberimiz'e bildirdi. Kur'an'da mealen, “Hani inkâr edenler seni tutuklamak, öldürmek ya da sürmek için tuzak kuruyorlardı; onlar tuzak kurarken Allah da tuzak kuruyordu; Allah, tuzak kuranların en hayırlısıdır” buyrulur (Enfâl, 30).",
         "Allah ona hicret izni verdi. Peygamberimiz, öğle vakti Hz. Ebû Bekir'in evine gelip hicret izni aldığını bildirdi. Hz. Ebû Bekir bunun üzerine sevinçten ağladı. Esmâ, bu hazırlıkta yolluk azığı beline bağladığı kuşakla ikiye ayırdığı için “Zâtü'n-nitâkayn” (iki kuşak sahibi) diye anıldı (Buhârî). Peygamberimiz Hz. Ali'yi kendi yatağına bıraktı ve ona, Mekkelilerin kendisine emanet ettiği malları sahiplerine vermesini söyledi. Gece, evini kuşatan müşriklerin arasından çıktı ve Hz. Ebû Bekir ile birlikte Mekke'nin güneyindeki Sevr Dağı'ndaki mağaraya sığındı.",
         "Müşrikler sabah yatakta Hz. Ali'yi görünce şaşırdılar; Peygamberimiz'i bulana yüz deve ödül koydular ve izi sürmeye başladılar. Üç gün boyunca mağarada kaldılar; Hz. Ebû Bekir'in oğlu Abdullah geceleri onlara Mekke'nin haberini getirdi, çoban Âmir b. Füheyre ise koyunlarını sürerek izleri silip süt getirdi (siyer rivayeti). Mağaranın girişinde örümcek ağı örüldüğü ve güvercin yuva yaptığı rivayetleri meşhurdur; ancak bunların senedi zayıf kabul edilir.",
         "Müşrikler iz sürüp mağaranın ağzına kadar geldi. Hz. Ebû Bekir, Buhârî'deki rivayete göre “Ey Allah'ın Resûlü, onlardan biri ayaklarının altına baksa bizi görür” dedi. Peygamberimiz “Ey Ebû Bekir, Allah'ın üçüncü olduğu iki kişi hakkında ne düşünüyorsun?” diye cevap verdi. Kur'an bu anı “Üzülme, çünkü Allah bizimle beraberdir” diye anlatır (Tevbe, 40). Allah da ona sükûnet ve huzur indirdi.",
         "Takipçiler döndükten sonra, kiraladıkları yol göstericiyle (Abdullah b. Üreykıt) gizli yollardan Medine'ye doğru yola çıktılar. Yolda Sürâka b. Mâlik onları yakalamak için peşlerine düştü; atı iki üç kez yere battı ve Sürâka sonunda vazgeçti. Bu sırada Peygamberimiz'in ona bir gün Kisrâ'nın bileziklerinin takılacağını müjdelediği rivayet edilir; bu müjde Hz. Ömer döneminde gerçekleşmiştir. Peygamberimiz, Kubâ'ya ulaşınca orada Kubâ Mescidi'ni kurdu, birkaç gün kaldı; sonra cuma günü Medine'ye girdi.",
         "Medine halkı Peygamberimiz'i büyük bir sevinç ve coşkuyla karşıladı. Herkes devesinin yularını tutmak, onu evinde ağırlamak istiyordu; Peygamberimiz, “Devenin yolunu açın, o emir almıştır” buyurdu. Devesi, bugünkü Mescid-i Nebevî'nin bulunduğu yerde çöktü; Peygamberimiz Ebû Eyyûb el-Ensârî'nin evine misafir oldu. Burada bir ev ve mescit kuruldu. Muhâcir ile Ensâr arasında kardeşlik kuruldu.",
         "Hicretin bir başka yönü de Mekke'ye bakışıdır. Peygamberimiz Mekke'den ayrılırken, rivayete göre, “Vallahi sen Allah'ın en hayırlı toprağısın ve Allah'a en sevgili yersin; eğer kavmim beni çıkarmasaydı çıkmazdım” demiştir (Tirmizî, İbn Mâce). Bu söz, vatan sevgisi ile din uğruna yapılan fedakârlığın bir arada olabileceğini gösterir.",
         "Hicret, sadece mekân değiştirmek değildi; Müslümanlar için yeni bir toplumun doğuşuydu. Medine'de ilk İslâm devleti şekillenmeye başladı, Medine Vesîkası ile farklı gruplar arasındaki ilişkiler düzenlendi. Hicret, İslâm tarihinde dönüm noktasıdır; sonradan Hz. Ömer döneminde hicri takvimin başlangıcı olarak kabul edilmiştir. Peygamberimiz Mekke'nin fethinden sonra, “Fetihten sonra hicret yoktur; cihat ve niyet vardır” buyurmuştur (Buhârî).",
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
         "Sebe halkı, Yemen'de yaşayan, refah içindeki bir topluluktu. Kur'an'da Sebe sûresi bu topluluğun adını taşır; Hz. Süleymân kıssasında anılan Sebe Melikesi de aynı bölgenin hükümdarıdır (Neml, 22-44). Kur'an'a göre onların yurtlarında Allah'ın işaretleri vardı: sağdan ve soldan iki bahçe. Onlara şöyle buyruldu: “Rabbinizin rızkından yiyin ve O'na şükredin. Güzel bir belde ve çok bağışlayan bir Rab!” (Sebe, 15).",
         "Bölge, bereketiyle ve güvenli yollarıyla tanınıyordu. Yemen, tarih boyunca baharat, buhur ve tütsü ticaretinin merkezlerinden biri olmuştur. Köylerin arası öyle yakın ve güvenliydi ki yolcular geceleri de gündüzleri de korkmadan dolaşabiliyordu. “Oralarda geceleri ve gündüzleri emniyet içinde yürüyün” denmişti (Sebe, 18). Tarihçiler, Sebe'nin Me'rib şehrinde büyük bir baraj bulunduğunu ve bölgenin tarım ile ticaretle zenginleştiğini aktarır.",
         "Me'rib Barajı, antik çağın en dikkate değer mühendislik eserlerinden biridir. Dağlardan gelen suları tutan baraj ve kanallar, vadinin iki yanındaki geniş bahçelerin sulanmasını sağlıyordu. Arkeolojik çalışmalar baraj kalıntılarının bugün de görülebildiğini ortaya koymuştur. Kur'an'daki “iki bahçe”, genellikle bu vadinin iki yakasındaki bahçeler olarak yorumlanır.",
         "Ancak halk, bu nimetlere şükretmek yerine yüz çevirdi. Kur'an'ın ifadesiyle, “Fakat onlar yüz çevirdiler” (Sebe, 16). Hatta güvenlik ve yakınlık yerine daha uzun ve zorlu yolculukları isteyerek, “Rabbimiz, yolculuklarımızın arasını uzat” dediler. Böylece kendi kendilerine zulmettiler (Sebe, 19). Bazı müfessirler bunu, nimet içinde şımaran ve sınırlarını aşan insanların bolluğu hafife almasının bir göstergesi olarak yorumlar. Nankörlüklerinin bu noktaya vardığı Kur'an'da bildirilir.",
         "Bunun üzerine Allah onlara Arim selini gönderdi (Sebe, 16). “Arim” kelimesini müfessirler, baraj anlamında ya da sel ve şiddetli akıntı anlamında açıklamışlardır. Tefsirlerde, barajın yıkıldığı ve suların ekinleri ve bahçeleri götürdüğü anlatılır; tarihçilere göre baraj birkaç kez yıkılıp onarılmış, son yıkılış İslâm'ın doğuşundan kısa bir zaman önceye denk gelmiştir. Barajın yıkılışının ayrıntıları tarihî rivayetlere dayanır, kesin değildir.",
         "Allah onların iki bahçesini, acı yemişli, ılgın ve az miktarda sidir ağacı bulunan iki bahçeye çevirdi (Sebe, 16). Bu, nankörlüklerinin karşılığıydı; Kur'an'ın ifadesiyle, “Biz bunu, nankörlük etmelerine karşılık onlara verdik. Biz ancak nankörleri cezalandırırız” (Sebe, 17). Sonunda halk dağıldı; Arap dilinde “Sebe halkı gibi dağıldılar” sözü, bir topluluğun darmadağın oluşunu anlatan atasözü hâline geldi (Sebe, 19). Rivayete göre Sebe'nin bazı kolları Yemen'den ayrılıp Medine ve Şam yönüne göç etti; Medine'deki Evs ve Hazrec kabilelerinin Yemen kökenli olduğu da söylenir.",
         "Sebe kıssası, nimetin sürekli olmadığını, ancak şükürle korunup artacağını gösterir. Kur'an'da mealen, “Andolsun, şükrederseniz elbette size artırırım; nankörlük ederseniz azabım pek şiddetlidir” buyrulur (İbrâhim, 7). Sebe halkının hikâyesi, bu âyetin tarihten canlı bir örneğidir.",
         "Kur'an'ın bu kıssayı anlatış biçimi dikkat çekicidir: önce nimet, sonra buyruk (“yiyin ve şükredin”), ardından yüz çevirme ve sonuçta ceza anlatılır. Bu sıra, birçok geçmiş toplumun hikâyesinin ortak şemasıdır. Bu nedenle âlimler Sebe kıssasını, nimetle imtihan edilen her toplum için tekrarlanabilir bir uyarı sayarlar.",
         "Kıssanın sonunda Allah, bunlarda “çok sabreden ve çok şükreden herkes için ibretler” bulunduğunu bildirir (Sebe, 19). Allah'ın verdiği bolluk ve güven, bir imtihandır; bu imtihanda sabreden ve şükreden kimseler için kıssada önemli dersler vardır. Nimeti Allah'tan bilmek, onu paylaşmak ve sınırı aşmamak, hem bireyler hem de toplumlar için bu kıssanın temel mesajıdır.",
     ],
     "dersler": ["Nimet şükürle artar, nankörlükle kaybolur.", "Güvenlik ve bolluk sonsuz değildir; Allah'ın bir lütfudur.", "Bereketi şükürle korumak gerekir.", "Geçmiş toplumların yurtları bize ibrettir.", "Refah içindeki toplumlar, nimeti hafife aldıklarında sarsılabilir."]},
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
         "Tahrîm sûresinin sonunda Allah, müminlere örnek olarak iki kadını anar. Birincisi Firavun'un eşi, ikincisi İmrân kızı Meryem'dir. Bundan önceki âyette ise Nûh'un ve Lût'un karıları, kâfirlere örnek olarak zikredilir; peygamber eşi olmak onları kurtarmamıştır. Âsiye'nin kıssası bunun tam tersidir: zorbanın eşi olmak, onun imanına engel olmamıştır (Tahrîm, 10-12).",
         "Firavun, Kur'an'da yeryüzünde azgınlaşan, kendisini ilah ilan eden zorbadır. “Ben sizin en yüce rabbinizim” demiş (Nâziât, 24), İsrâiloğulları'nın erkek çocuklarını öldürtüp kadınlarını sağ bırakarak zulüm uygulamıştır (Kasas, 4). Eşi Âsiye ise Allah'a iman etmişti. Hadislerde adı verilmiştir: Peygamberimiz, Âsiye'yi “kadınların kemale erenlerinden” biri olarak anmıştır (Buhârî, Enbiyâ 32; Müslim). Kur'an onun adını anmaz, yalnız “Firavun'un karısı” der.",
         "Âsiye'nin yaşadığı ilk olay, Mûsâ'nın nehirde sandık içinde bulunmasıdır. Annesi, Allah'ın ilhamıyla onu emzirdikten sonra sandığa koyup Nil'e bırakmıştı. Kasas sûresine göre Firavun'un ailesi onu sandıktan çıkardı ve Âsiye, “Bu benim için de senin için de gözümün nurudur, onu öldürmeyin; belki bize yararı dokunur, ya da onu evlat ediniriz” dedi (Kasas, 9). Böylece Mûsâ onun himayesinde büyüdü; Allah onun sevgisini Âsiye'nin kalbine yerleştirmişti. Bu, Allah'ın takdirinin ne kadar ince işlediğini gösterir: Firavun'un düşmanı olacak çocuk, Firavun'un sarayında büyütüldü.",
         "Âsiye, sarayın ihtişamı ve eşinin zulmü içinde yaşadı. Saray hayatı ona her türlü dünya nimetini sunuyordu; ancak o, bu nimetleri değil, Allah'ın rızasını seçti. Mûsâ peygamberlik görevini aldıktan sonra Firavun'a çağrıda bulundu; Âsiye'nin bu süreçte Mûsâ'ya iman ettiği rivayet edilir. Kur'an bunun ayrıntılarını vermez; yalnızca onun imanını ve duasını bildirir.",
         "Kur'an'daki dua şöyledir: “Rabbim! Bana katında, cennette bir ev yap; beni Firavun'dan ve onun işlediği kötülüklerden kurtar, beni zalim topluluktan da kurtar” (Tahrîm, 11). Dikkat çeken yön, onun evinin “yanında, cennette” istenmesidir; yani dünyadaki saray ona yetmez, asıl yurdu ahiret olarak görür. Önce komşuyu, sonra evi isteyen bu ifade, Allah'ın yakınlığının her nimetten üstün olduğunu anlatır. Dua, aynı zamanda iki yönlüdür: hem kötülüğün sahibinden hem de onun amellerinden kurtuluş istenmiştir.",
         "Âsiye'nin Firavun tarafından eziyet edildiği ve şehit edildiği yönünde rivayetler vardır; Firavun'un onu cezalandırdığı, ağır bir taşla öldürmek istediği ve onun gözünün önünde cennetteki evini gördüğü anlatılır. Ancak bu rivayetlerin ayrıntıları sahih ve kesin değildir. Kur'an yalnızca onun imanını, duasını ve örnek oluşunu bildirir.",
         "Peygamberimiz'e göre cennet kadınlarının en üstünleri arasında Meryem, Hatice, Fâtıma ve Âsiye zikredilir (Ahmed b. Hanbel). Bu da onun Allah katındaki yüksek makamına işaret eder. Âsiye, Meryem ile birlikte örnek gösterilir; zira biri en zorba kişinin yanında, diğeri ise iffet ve teslimiyetle iman etmiştir.",
         "Âsiye'nin hikâyesi, sorumluluk anlayışı bakımından da önemlidir. Kur'an, her insanın kendi amelinden sorumlu olduğunu bildirir: “Hiçbir günahkâr, başkasının günah yükünü yüklenmez” (En'âm, 164). Âsiye, eşinin günahını taşımadı; Nûh'un ve Lût'un karıları ise kocalarının peygamberliğiyle kurtulmadı. Bu ilke, kurtuluşun kişinin kendi tercihine bağlı olduğunu gösterir.",
         "Bu kıssa, kişinin içinde bulunduğu ortam ne kadar bozuk olursa olsun, imanını koruyabileceğini ve çevrenin kötülüğünün onu mazur kılmadığını gösterir. Âsiye, en zorba kişinin yanında bile imanını yaşayabilmiştir. Allah'a sığınmak, dua etmek ve hakka sarılmak müminin en büyük gücüdür. Âsiye'nin duası, her çağda zor şartlar altında imanını korumaya çalışanlar için örnek olmuştur.",
     ],
     "dersler": ["İnanç, ortam ne olursa olsun korunabilir.", "Sığınma ve dua müminin gücüdür.", "Dünya ihtişamı yerine cennetteki yurdu istemek.", "Kötülüğe ortak olmamak, kişiyi mazur kılmayan bir sorumluluktur.", "Merhamet ve şefkat, en zor ortamlarda bile hayra vesile olur."]},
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
         "İsrâ ve Mi'râc, Peygamberimiz (s.a.v.) için büyük bir teselli ve ikram olarak bir gecede gerçekleşen mucizevî yolculuktur. Bu olay, Peygamberimiz'in amcası Ebû Tâlib ve eşi Hz. Hatice'yi kaybettiği, Tâif'te taşlandığı çetin yılların ardından, hicretten önce yaşanmıştır. Olayın kesin tarihi konusunda rivayetler farklıdır; yaygın kanaat, hicretten bir iki yıl kadar önce ve Recep ayında gerçekleştiği yönündedir.",
         "İsrâ sûresinin ilk âyeti mealen şöyledir: “Kulunu bir gece Mescid-i Harâm'dan, çevresini mübarek kıldığımız Mescid-i Aksâ'ya götüren Allah noksan sıfatlardan uzaktır; ona âyetlerimizden göstermek için” (İsrâ, 1). Hadislerde anlatıldığına göre Peygamberimiz Kâbe'nin yanında, Hatîm'de uyku ile uyanıklık arasındayken Cebrâil geldi; göğsü yarılıp kalbi zemzemle yıkandı, hikmet ve imanla dolduruldu (Buhârî, Müslim).",
         "Sonra Peygamberimiz Cebrâil ile birlikte Burak adlı bineğe binerek Kudüs'e gitti. Orada Mescid-i Aksâ'da peygamberlerle namaz kıldı; Peygamberimiz'in imam olduğu rivayet edilir (Müslim). Daha sonra kendisine bir kap süt, bir kap şarap sunuldu; Peygamberimiz sütü seçti. Cebrâil, “Fıtratı seçtin; şarabı seçseydin ümmetin sapardı” dedi (Buhârî, Müslim).",
         "Ardından göklere yükseltildi. Sahih hadislerde, çeşitli semâlarda Hz. Âdem, Hz. Îsâ ile Hz. Yahyâ, Hz. Yûsuf, Hz. İdrîs, Hz. Hârûn, Hz. Mûsâ ve yedinci semâda Hz. İbrâhim ile karşılaştığı bildirilir. Hz. İbrâhim, Beyt-i Ma'mûr'a sırtını dayamış olarak oturuyordu; orası, her gün yetmiş bin meleğin girdiği, bir daha geri dönmediği bir mekândır. Peygamberimiz sonra Sidretü'l-müntehâ'ya ulaştı.",
         "Necm sûresinde onun Sidretü'l-müntehâ'nın yanında Cebrâil'i asıl suretinde gördüğü anlatılır; mealen, “Gözü şaşmadı, haddi aşmadı. Andolsun, Rabbinin en büyük âyetlerinden bir kısmını gördü” (Necm, 17-18). Kalbin gördüğünü yalanlamadığı da yine aynı sûrede bildirilir (Necm, 11). Bu, sürekli aklın alamayacağı bir tecrübeydi ve Peygamberimiz bunu ümmetine ne kadar aktarabilirse o kadar anlatmıştır. Rivayete göre bu yolculukta ona Bakara sûresinin son iki âyeti de verildi (Müslim).",
         "Bu yolculuğun en önemli sonucu namazın farz kılınmasıdır. Hadislere göre önce günde elli vakit namaz emredildi. Dönüşte Hz. Mûsâ, ümmetinin buna gücü yetmeyeceğini söyleyerek Peygamberimiz'e Allah'tan hafifletme istemesini tavsiye etti. Peygamberimiz defalarca döndü; sayı beşe indirildi. Allah, bu beş vaktin sevabını elli vakit olarak verdi (Buhârî, Müslim). Bu, namazın ne kadar değerli bir hediye olduğunu gösterir.",
         "Sabah olunca Peygamberimiz olanı Mekkelilere anlattı. Müşrikler alay etti; kimileri Ebû Bekir'e giderek durumu duyurdu, zayıf imanlı bazı kimseler de sarsıldı. Hz. Ebû Bekir ise, “O söylediyse doğrudur” diyerek tasdik etti ve “Sıddîk” lakabını aldı. Müşrikler, Kudüs'ü görmüş olanlar bulunduğu için Mescid-i Aksâ'yı tarif etmesini istediler. Peygamberimiz'in anlattığına göre, bu sırada Allah Mescid-i Aksâ'yı gözünün önüne getirdi ve o, baktığı gibi ayrıntılı biçimde tarif etti (Müslim).",
         "Mi'râc, Peygamberimiz'e verilen kıymetin ve namazın yüceliğinin göstergesidir. Mü'min her namazda Rabbine yönelir; bu nedenle “Namaz mü'minin miracıdır” sözü yaygın olarak söylenir (bu söz hadis olarak sabit olmasa da anlamı doğrudur). Mi'râc, aynı zamanda İslâm'ın üç mukaddes mescidinden ikisinin, Mescid-i Harâm ve Mescid-i Aksâ'nın, bir yolculukla bağlandığını gösterir; Mescid-i Aksâ'nın Müslümanlar için ilk kıble ve kutsal bir mekân olması bunun işaretidir.",
     ],
     "dersler": ["Namaz mü'minin miracıdır; en büyük hediyedir ve özenle kılınmalıdır.", "Allah'ın gücü akılla sınırlandırılamaz; gaybî haberlere iman edilir.", "Zorluktan sonra ikram vardır; sıkıntılı günlerin ardından Allah teselli eder.", "Hz. Ebû Bekir gibi doğru olana teslimiyet göstermek güven kazandırır.", "Mescid-i Harâm ve Mescid-i Aksâ, Müslümanlar için özel bir manevî bağın sembolüdür."]},
    {"id": "kabe", "tur": "sure", "emoji": "🕋", "ad": "Kâbe'nin İnşası", "kaynak": "Bakara, 125-129; Hac, 26-27",
     "ozet": [
         "Kâbe, yeryüzünde insanlar için kurulan ilk ibadet evidir (Âl-i İmrân, 96). Hz. Ebû Zer'in rivayet ettiği hadiste Peygamberimiz (s.a.v.), yeryüzünde ilk yapılan mescidin Mescid-i Harâm olduğunu, ikincisinin Mescid-i Aksâ olduğunu ve aralarında kırk yıl bulunduğunu bildirmiştir (Buhârî, Müslim). Bakara sûresi bu evin Hz. İbrâhim ve Hz. İsmâil tarafından yükseltilişini anlatır. Bazı rivayetler Kâbe'nin daha önce de bir ibadet yeri olduğunu söyler; fakat Kur'an'da açıkça bildirilen, İbrâhim ile İsmâil'in onun temellerini yükselttiğidir.",
         "Hadisteki anlatıma göre Hz. İbrâhim, Allah'ın emriyle eşi Hacer'i ve küçük oğlu İsmâil'i Mekke'nin kurak vadisine bıraktı. Orada su ve ekin yoktu. İbrâhim giderken kalbinden şöyle dua etti: “Rabbimiz, ben soyumdan bir kısmını senin kutsal evinin yanında, ekin bitmeyen bir vadiye yerleştirdim; namazı kılsınlar diye... Onlara meyvelerden rızık ver” (İbrâhim, 37). Hacer susuzluktan Safâ ile Merve arasında koştu; Allah'ın ikramıyla Zemzem kaynağı çıktı. Bu olay, bugün sa'y ibadetinde hatırlanır. Zemzem sayesinde bölgeye Cürhümlüler yerleşti ve İsmâil onlardan evlenip büyüdü.",
         "Kur'an'a göre Allah, Kâbe'yi insanlar için toplanma yeri ve güvenli bir yer kıldı; İbrâhim'in makamını da namaz kılınacak bir yer edinmelerini bildirdi. İbrâhim ve İsmâil'e, “Evimi, tavaf edenler, orada kalanlar, rükû ve secde edenler için temiz tutun” diye emretti (Bakara, 125).",
         "İsmâil büyüyünce İbrâhim yeniden Mekke'ye geldi. Buhârî'deki uzun hadise göre İbrâhim, İsmâil'e Allah'ın kendisine bir ev yapmayı emrettiğini söyledi ve İsmâil de ona yardım etti. İsmâil taş taşıdı, İbrâhim duvarı yükseltti; duvar yükselince bir taşa çıkıp çalıştı. Bu taş, bugün Makâm-ı İbrâhim olarak bilinir. Baba oğul inşa sürerken şu duayı da okuyorlardı: “Rabbimiz, bizden kabul buyur; şüphesiz sen işitirsin, bilirsin.”",
         "Bakara sûresine göre bu iki peygamber, işlerinin sadece binayı kurmak olmadığını, onu kabul etmesi için Allah'a yalvarmanın da gerektiğini biliyorlardı. Mealen, “Rabbimiz, ikimizi sana teslim olmuş kıl; soyumuzdan da sana teslim olmuş bir ümmet çıkar; bize ibadet usullerimizi göster, tövbemizi kabul et; şüphesiz sen tövbeleri çok kabul edensin, çok merhametlisin” diye dua ettiler. Aynı duanın devamında soylarından, onlara âyetlerini okuyacak, Kitab'ı ve hikmeti öğretecek, onları arındıracak bir elçi göndermesini istediler (Bakara, 129). Müfessirler bu duayı, Peygamberimiz'in gelişiyle ilişkilendirirler.",
         "Hac sûresinde ise Allah, İbrâhim'e Kâbe'nin yerini hazırladığını, hiçbir şeyi kendisine ortak koşmamasını ve evini tavaf edenler, orada duranlar, rükû ve secde edenler için temiz tutmasını bildirir. Ardından Allah, “İnsanlar içinde hac için çağrı yap; sana yaya olarak ve uzak yollardan gelen yorgun develer üzerinde gelsinler” der (Hac, 26-27). Bu çağrı yüzyıllar boyu sürmüş, bugün de milyonlarca Müslüman her yıl hac ve umre için Kâbe'ye yönelmektedir.",
         "Kâbe daha sonra çeşitli dönemlerde onarıldı. Peygamberimiz otuz beş yaşlarındayken, Kureyş Kâbe'yi yeniden yaparken Hacerülesved'in yerine konması konusunda anlaşmazlık çıktı; Peygamberimiz, taşı bir örtüye koyup her kabilenin örtüyü birlikte kaldırmasını önererek barışçıl bir çözüm buldu. Kureyş'in elindeki malzeme yetmediği için Kâbe'nin bir kısmı (Hatîm) dışarıda kaldı. Hz. Âişe'nin rivayetine göre Peygamberimiz, Kâbe'yi İbrâhim'in temelleri üzerine yeniden yapmayı arzu etmiş, fakat insanlar daha yeni Müslüman oldukları için buna yönelmemiştir (Buhârî, Müslim).",
         "Kâbe'nin kıyamete kadar Müslümanlar için bir merkez olması, İbrâhim ve İsmâil'in dualarının bereketini gösterir. İsmâil ve soyu, Mekke bölgesinde uzun süre Kâbe'ye hizmet etti; daha sonra Kâbe'ye putlar da sokulmuş, tevhid inancı bozulmuştu. Peygamberimiz, Mekke'nin fethinde Kâbe'yi putlardan temizledi ve onu yeniden İbrâhim'in tevhid mirasına döndürdü. Böylece Kâbe, ilk günkü amacına geri kavuştu.",
         "Kâbe'nin ibadet etmenin yönü olması, Müslümanların birliğini sembolize eder. Dünyanın dört bir yanındaki mü'minler, farklı dil, ırk ve ülkelerden olsalar da, aynı yöne dönüp aynı Rab'be kulluk eder. Hac sırasında da milyonlarca insan aynı beyaz ihram içinde, aynı çağrıya “Lebbeyk Allâhümme lebbeyk” diyerek cevap verir; bu, İbrâhim'in yüzyıllar önce yaptığı çağrının bir devamıdır.",
         "Müslümanlar günde beş vakit namazı Kâbe'ye yönelerek kılar. Kâbe'ye secde edilmez; o bir yönelme noktasıdır ve Müslümanların birliğinin sembolüdür. Bu hikâye, tek Allah'a ibadet için kurulan bir evin, iki peygamberin dualarıyla, sabırlarıyla ve ihlâsıyla nasıl kıyamete dek sürecek bir merkez olduğunu gösterir.",
     ],
     "dersler": ["İyi amel ihlâsla yapılır ve kabul edilmesi için dua edilir.", "Baba ile oğul, hayırlı işte birlikte çalışır; aile ibadet ve hizmette dayanışır.", "Allah'ın evini temiz tutmak ve ibadet edenlere hizmet etmek büyük bir görevdir.", "Allah'a tevekkül eden, çöl ortasında bile rızık bulur.", "İyi bir işi yapan, sonraki nesillerin hidayetini de dilemelidir."]},
    {"id": "zulkifl", "tur": "sure", "emoji": "🌱", "ad": "Hz. Zülkifl ve Hz. İlyâs", "kaynak": "Enbiyâ, 85-86; Sâd, 48; Sâffât, 123-132",
     "ozet": [
         "Kur'an'da bazı peygamberler uzun uzun anlatılırken bazıları yalnızca kısa bir övgüyle anılır. Hz. Zülkifl ve Hz. İlyâs bu ikinci gruptandır. Onların kıssası, ayrıntılı bir olay anlatımından çok, peygamberlik görevinin özünü, yani tevhid daveti, sabır ve salih ameli hatırlatır. Kur'an'daki bilgiler sınırlıdır; fazla ayrıntıya ise tefsir ve rivayetler aracılığıyla ulaşılır. Bu rivayetler kesin olmadığı için “rivayete göre” diye anılmalıdır.",
         "Hz. Zülkifl, Enbiyâ sûresinde Hz. İsmâil ve Hz. İdrîs ile birlikte anılır: “İsmâil'i, İdrîs'i ve Zülkifl'i de an; hepsi sabredenlerdendi. Onları rahmetimize kattık; çünkü onlar salih kimselerdi” (Enbiyâ, 85-86). Sâd sûresinde, “İsmâil'i, Elyesa'ı ve Zülkifl'i de an; hepsi seçkinlerdendir” buyrulur (Sâd, 48). Kur'an, ne kavmini ne de hayatını anlatır; yalnızca onu sabırlılar ve salihler arasında zikreder.",
         "Bazı müfessirler Zülkifl'in, kendisine verilen bir sorumluluğu (hüküm vermek, oruç tutmak ve ibadete devam etmek gibi) yerine getirme sözü verdiğini ve bunda sabırla devam ettiğini rivayet eder. Rivayetlerden birinde, o dönemin hükümdarının ya da peygamberinin yaşlanıp yerine bir halef aradığı, Zülkifl'in gündüz oruç tutup gece namaz kılma, hüküm verirken öfkelenmeme şartlarını yerine getirmeyi vaat ettiği anlatılır. Adının anlamı olan “kifl sahibi”, yani üstlendiği sorumluluğu eksiksiz yapan kişi olduğunu söyleyenler de vardır. Bu rivayetler kesin değildir.",
         "Zülkifl'in kimliği konusunda da farklı görüşler vardır. Bazı âlimler onu Kitab-ı Mukaddes'te geçen Hezekiel (Hizkıl) olabileceği yönünde yorumlamış, bazıları ise Elyesa' (Elişa) ya da Îlyâs'ın halefi gibi başka isimlerle ilişkilendirmiştir; ancak bu konuda kesin bir hüküm yoktur. Dolayısıyla ihtiyatlı olanı, Kur'an'ın verdiği kadarıyla yetinmektir: o, Allah'ın seçip rahmetine kattığı salih ve sabırlı bir peygamberdir.",
         "Hz. İlyâs ise Sâffât sûresinde biraz daha ayrıntılı anlatılır. Mealen, o da elçilerdendi. Kavmine, “Allah'tan korkmaz mısınız? Yaratıcıların en güzelini bırakıp Ba'l'a mı yalvarıyorsunuz? Allah sizin de Rabbiniz, önceki atalarınızın da Rabbidir” dedi (Sâffât, 123-126). Ba'l, o dönemin kavminin taptığı bir putun adıdır. Tefsir ve tarih kaynaklarına göre bu putun merkezi Şam çevresinde, bugünkü Lübnan topraklarındaydı; Kitab-ı Mukaddes de bu kıssayı Îlyâ (Elijah) adıyla anlatır. Ancak Kur'an bu ayrıntılara girmez.",
         "Kavmi onu yalanladı. Kur'an bu durumun sonucunu, “Onlar da onu yalanladılar; artık onlar mutlaka azaba götürüleceklerdir; yalnız Allah'ın ihlâslı kulları bunun dışındadır” diye bildirir (Sâffât, 127-128). Yani yalanlayanların bir bölümü cezaya, ihlâslı kullar ise kurtuluşa erecektir. Allah, İlyâs'ı ve onun kavmindeki iyi insanları gözetmiştir.",
         "Allah, İlyâs'ı övdü ve sonraki nesiller arasında güzel bir ün bıraktı: “Sonradan gelenler arasında onun için güzel bir ün bıraktık: İlyâsîn'e selâm olsun” (Sâffât, 129-130). Âyetteki “İlyâsîn” ifadesini müfessirler Hz. İlyâs'ın bir başka söylenişi olarak anlamıştır. Kur'an son olarak, “Biz iyilik edenleri böyle ödüllendiririz; o bizim mü'min kullarımızdandı” der (Sâffât, 131-132). Hz. İlyâs, En'âm sûresinde de Hz. Zekeriyyâ, Yahyâ ve Îsâ ile birlikte “salihler” arasında sayılır (En'âm, 85).",
         "Bu iki peygamber, tevhid mücadelesinde sabrın ve ihlâsın örnekleridir. Hz. Zülkifl sabrı, Hz. İlyâs ise cesaretle hakkı duyurmayı hatırlatır. Kur'an'ın bu kısa anlatımı bize şunu öğretir: Peygamberlerin değeri, yalnızca anlatılan olayların çokluğuyla değil, Allah katındaki makamları ve ihlâsıyla ölçülür.",
     ],
     "dersler": ["Sabır ve salih amel peygamberlerin ortak vasfıdır.", "Hakkı anlatırken yılmamak, halk yalanlasa bile görevi sürdürmek gerekir.", "Üstlenilen sorumluluk eksiksiz yerine getirilmelidir.", "Allah güzel davranan kullarının adını hayırla yâd ettirir.", "Bilmediğimiz ayrıntılarda Kur'an'ın söylediğiyle yetinmek gerekir."]},
    {"id": "hatice", "tur": "dini", "emoji": "💛", "ad": "Hz. Hatice ve İlk Destek", "kaynak": "Buhârî, Bed'ü'l-vahy 3; siyer",
     "ozet": [
         "Hz. Hatice, Mekke'nin saygın ve iffetli bir hanımıydı; Kureyş'in Esed oğulları kolundandı. Ticaretteki başarısı ve ahlâkıyla tanınır, bu yüzden Cahiliye döneminde bile “Tâhire” (temiz, arı) diye anılırdı. Daha önce evlenmiş, dul kalmıştı. Ticaret yapan biri olarak, kendi adına çalışacak güvenilir kişiler arıyordu.",
         "Peygamberimiz (s.a.v.)'in dürüstlüğünü ve güvenilirliğini duyunca ona kendi malıyla Şam'a ticaret yolculuğu teklif etti. Peygamberimiz bu yolculukta onun kölesi Meysere ile birlikte gitti. Yolculuktan döndüklerinde, hem büyük bir kâr elde edildi hem de Meysere, yol boyunca gördüğü güzel ahlâkı ve olağanüstü bazı hâlleri Hatice'ye anlattı (siyer rivayetleri). Hz. Hatice bu özelliklerden etkilendi. Peygamberimiz yirmi beş yaşındayken onunla evlendi. Rivayete göre Hatice o sırada kırk yaşındaydı; Peygamberimiz'in İbrâhim dışındaki bütün çocukları onunla olmuştur.",
         "Peygamberimiz kırk yaşına yaklaşırken Hira Mağarası'na çekilip orada ibadet etmeye başladı. Bir gün Cebrâil gelip ona, “Oku!” dedi. Peygamberimiz, “Ben okuma bilmem” cevabını verince Cebrâil onu üç kez sıkıp bıraktı. Peygamberimiz, Buhârî'nin rivayetine göre, titreyen yüreğiyle eve döndü ve Hz. Hatice'ye “Beni örtün, beni örtün” dedi. Üstü örtüldü, korkusu geçince olanı anlattı ve “Kendimden korktum” dedi.",
         "Hz. Hatice'nin cevabı, hadis kaynaklarında şöyle aktarılır: “Hayır, vallahi Allah seni asla utandırmaz. Sen akrabalık bağlarını gözetir, yük taşıyanın yükünü paylaşır, yoksulu kazandırır, misafiri ağırlar ve hak yolunda gelen musibetlerde yardım edersin.” Bu sözler, Peygamberimiz'in vahiyden önceki ahlâkının en güzel tanığıdır. Hatice onu korkuyla baş başa bırakmadı; mantıklı bir güvenle, kişinin karakterinden sonucu çıkarmıştı: iyilik yapan birini Allah yüzüstü bırakmaz.",
         "Sonra Hz. Hatice onu amcasının oğlu Varaka b. Nevfel'e götürdü. Varaka, Câhiliye döneminde Hıristiyanlığı seçmiş, İbrânîce yazmayı bilen, Kitab-ı Mukaddes'ten yazılar kopyalayan yaşlı ve gözleri görmeyen biriydi. Olanları dinleyince, “Bu, Allah'ın Mûsâ'ya indirdiği Nâmûs'tur (Cebrâil). Keşke kavmin seni çıkaracakları gün genç olsaydım” dedi. Peygamberimiz, “Onlar beni çıkaracak mı?” diye sorunca, “Evet, senin getirdiğin gibi bir şey getiren herkese düşmanlık edilmiştir” cevabını verdi. Varaka kısa süre sonra vefat etti ve vahiy bir süre kesildi.",
         "Hz. Hatice, kadınlar ve erkekler arasında Peygamberimiz'e ilk iman eden kişi olarak bilinir. Servetini İslâm davetine adadı; müşriklerin Peygamberimiz ve ailesine uyguladığı boykot döneminde, Şi'b-i Ebî Tâlib'de yaklaşık üç yıl süren açlık, yoksunluk ve sıkıntıda onun yanında sabretti. Yaşlanmış bir kadın olarak bu çileye katlanması, imanındaki sağlamlığı gösterir.",
         "Peygamberimiz'e göre Cebrâil bir gün gelip, “Ey Allah'ın Resûlü! Hatice, yanında bir kap yemek ya da içecek ile geliyor; ona Rabbinden ve benden selâm söyle, ona cennette inciden, içinde gürültü ve yorgunluk bulunmayan bir ev müjdele” demiştir (Buhârî, Müslim). Hz. Hatice, nübüvvetin onuncu yılında, Ebû Tâlib'in vefatından kısa süre sonra, hicretten yaklaşık üç yıl önce vefat etti. Peygamberimiz için bu yıl o kadar ağırdı ki ona “hüzün yılı” (senetü'l-huzn) denir.",
         "Vefatından sonra da Peygamberimiz onu sürekli hayırla andı. Hz. Âişe, Peygamberimiz'in başka hiçbir eşi için Hatice kadar kıskanmadığını söyler; çünkü Peygamberimiz onu sıkça anar, kesilen koyunun etinden Hatice'nin dostlarına da gönderirdi. Hatice'yi “Allah bana ondan daha hayırlısını vermedi; herkes beni inkâr ederken o bana inandı; insanlar beni mahrum ederken o malıyla bana destek oldu” diye anmıştır (Ahmed b. Hanbel).",
     ],
     "dersler": ["Zor zamanda güven ve moral vermek büyük iyiliktir.", "Eş, en yakın destektir; iyi bir yoldaş davaya güç katar.", "Güzel ahlâk, kişinin en iyi referansıdır.", "Malı ve imkânı hak yolunda harcamak kıymetlidir.", "Vefa ve hayırla anmak, ölümden sonra da sürdürülen bir bağlılıktır."]},
    {"id": "ebubekir", "tur": "dini", "emoji": "🤍", "ad": "Hz. Ebû Bekir'in Sadâkati", "kaynak": "Buhârî; siyer",
     "ozet": [
         "Hz. Ebû Bekir, Mekke'nin Teym oğulları kolundan Abdullah b. Ebî Kuhâfe'dir. Peygamberimiz (s.a.v.)'in çocukluktan beri arkadaşıydı ve erkekler arasında ilk iman edenlerden biri olarak bilinir. Mekke'de güvenilir, cömert, soy bilgisini iyi bilen ve ahlâkıyla sevilen bir tüccardı. İslâm'ı kabul eder etmez, bu dini yaymaya çalıştı; Hz. Osman, Zübeyr ve Abdurrahman b. Avf gibi pek çok kişinin onun aracılığıyla Müslüman olduğu rivayet edilir.",
         "İslâm'ı kabul ettikten sonra kendi malıyla, işkence gören köleleri satın alıp azat etti; Bilâl-i Habeşî onlardan biridir. Bilâl, Ümeyye b. Halef'in elinde Mekke'nin sıcak kumları üzerinde işkence görürken Hz. Ebû Bekir onu satın alıp özgür bıraktı. Bu yolla yedi kişi kadar mü'minin özgürlüğüne kavuştuğu anlatılır. Kur'an'da, mealen, “Çekinen kimse, ondan uzak tutulacaktır; o ki malını arınmak için verir” (Leyl, 17-18) âyetlerinin onun hakkında indiği rivayet edilir.",
         "Mi'râc olayını sabah Peygamberimiz Mekkelilere anlatınca, müşrikler heyecanla Hz. Ebû Bekir'e koştular: “Arkadaşın bir gecede Kudüs'e gidip geldiğini ve göklere çıktığını söylüyor, buna inanır mısın?” Hz. Ebû Bekir, “O mu söyledi?” diye sordu. Evet denince, “Öyle söylediyse doğru söylemiştir” dedi. Bu teslimiyet nedeniyle ona “es-Sıddîk” (çok doğru ve tasdik eden) lakabı verildi.",
         "Hicret yolculuğunda Peygamberimiz'in yoldaşı da o oldu. İkisi Sevr Mağarası'nda üç gün saklandı. Müşrikler mağaranın ağzına kadar geldiğinde Hz. Ebû Bekir endişelendi; kendisi için değil, Peygamberimiz için korkuyordu. Peygamberimiz ona, mealen, “Üzülme, Allah bizimle beraberdir” dedi (Tevbe, 40). Bu olay Kur'an'da “mağaradaki iki kişiden ikincisi” diye anılır. Ayrıca bu yolculuk için hazırlık yapan, develeri yıllar önce besleyen ve kızları Esmâ ile Âişe'nin yardımlarıyla yolculuğu organize eden de o ve ailesiydi.",
         "Hicretin dokuzuncu yılında Tebük seferi için yardım istenince sahabîler malından getirdi. Hz. Ömer, bu defa Ebû Bekir'i geçeceğini düşünerek malının yarısını getirdi. Hz. Ebû Bekir ise bütün malını getirdi. Peygamberimiz, “Ailene ne bıraktın?” diye sorunca, “Onlara Allah'ı ve Resûlünü bıraktım” cevabını verdi. Hz. Ömer, “Ona hiçbir konuda yetişemem” demek zorunda kaldı (Tirmizî, Ebû Dâvûd).",
         "Peygamberimiz onun hakkında, “Hiçbir kimsenin malı bana Ebû Bekir'in malı kadar fayda vermedi” buyurmuş, “Ümmetimden birini halîl (en yakın dost) edinseydim Ebû Bekir'i edinirdim” demiştir (Buhârî, Müslim, Tirmizî). Hastalığı sırasında Peygamberimiz, mescidde ona imamlık görevi verdi; sahabîler bunu, halifelik konusunda önemli bir işaret saydılar.",
         "Peygamberimiz vefat ettiğinde herkes şaşkına dönmüştü; Hz. Ömer bile sarsılmıştı. Sakin kalan ve ümmeti toparlayan Hz. Ebû Bekir oldu. Hücrede Peygamberimiz'in mübarek yüzünü açıp öptü, çıkıp topluluğa şöyle seslendi: “Kim Muhammed'e tapıyorsa bilsin ki Muhammed ölmüştür; kim Allah'a tapıyorsa bilsin ki Allah diridir ve ölmez.” Ardından Âl-i İmrân sûresinin 144. âyetini okudu; sahabîler âyeti yeniden öğrenmiş gibi oldu (Buhârî).",
         "Hz. Ebû Bekir'in ibadet ve tevazuu da bilinir. Peygamberimiz, “Kim kibirlenerek elbisesini yerde sürürse Allah ona bakmaz” buyurunca, Ebû Bekir'in, “Elbisemin bir tarafı kendiliğinden sarkıyor” demesi üzerine, “Sen bunu kibirle yapanlardan değilsin” cevabını almıştır (Buhârî). Bu, hem onun kendini sürekli hesaba çekişini hem de Peygamberimiz'in ona duyduğu güveni gösterir. Ona cennetin kapılarının hepsinden çağrılacağı müjdesi de verilmiştir (Buhârî, Müslim).",
         "Ebû Bekir ilk halife seçildi. İki yıl üç ay kadar süren halifeliği boyunca Usâme ordusunu gönderdi, zekât vermeyenler ve sahte peygamberlerle mücadele etti, Yemâme Savaşı'nda çok sayıda Kur'an hâfızı şehit olunca Kur'an'ın bir mushafta toplanmasını başlattı. Hicretin 13. yılında vefat etti ve Peygamberimiz'in yanına defnedildi. Hz. Ebû Bekir'in hayatı, imanda teslimiyetin, malda cömertliğin ve sıkıntıda sebatın örneğidir.",
     ],
     "dersler": ["Doğruluk ve teslimiyet güven kazandırır.", "İnfak, ihlâsla yapılınca değerlidir; gerçek zenginlik Allah'a güvenmektir.", "Zor anlarda dost ve yoldaş olmak büyük erdemdir.", "Kriz zamanlarında sakin kalmak ve ümmeti toparlamak liderlik gerektirir.", "Malı mazlumları kurtarmak için harcamak en güzel yatırımlardandır."]},
    {"id": "omer", "tur": "dini", "emoji": "📜", "ad": "Hz. Ömer'in Müslüman Olması", "kaynak": "Siyer (İbn İshak, İbn Sa'd)",
     "ozet": [
         "Ömer b. Hattâb, Mekke'de gücü, cesareti ve kararlılığıyla tanınan Adî oğulları kabilesinden bir kimseydi. Cahiliye döneminde hakemlik ve elçilik gibi görevlerde bulunmuştu. İslâm'ın ilk yıllarında Müslümanlara karşı sert tutum sergileyen müşriklerin başında geliyordu. Siyer kaynaklarına göre, Müslüman olan bazı kimselere kendisi de eziyet etmişti. Habeşistan'a hicret eden Müslümanların ardından da Mekke'de huzursuzluk artmış, Ömer'in öfkesi bu ortamda büyümüştü.",
         "Peygamberimiz (s.a.v.) bu dönemde, rivayete göre, “Allah'ım, İslâm'ı Ebû Cehil b. Hişâm veya Ömer b. Hattâb'dan biriyle güçlendir” diye dua etmişti (Tirmizî). Bu dua, bir Müslüman'ın inanmayan iki güçlü kişiye bile umutla baktığını gösterir. Allah, bu duayı Ömer hakkında kabul etti. Bir gün Ömer, kılıcını kuşanıp Peygamberimiz'e karşı çıkma niyetiyle yola düştü. Rivayete göre Peygamberimiz o sırada Safâ yakınındaki Erkam'ın evinde bulunuyordu.",
         "Yolda Nuaym b. Abdullah, gizlice Müslüman olmuş biriydi ve onunla karşılaştı. Ömer'in niyetini anlayınca, “Önce kendi evini düzelt; kız kardeşin Fâtıma ve eniştesi Saîd Müslüman oldu” dedi. Ömer öfkeyle kız kardeşinin evine gitti. İçeride Habbâb b. Eret onlara Kur'an öğretiyordu. Ömer'in geldiğini duyunca Habbâb saklandı. Ömer içeri girip bir ses işittiğini söyledi, sonra eniştesine vurdu; kız kardeşi araya girince onu da yaraladı, yüzünden kan aktı.",
         "Kız kardeşi kan içinde kalmasına rağmen yılmadı ve, “Evet, Müslüman olduk; yapacağını yap” dedi. Bu cesaret ve kararlılık Ömer'i derinden etkiledi, kız kardeşinin yüzündeki kanı görünce pişmanlık duydu. Okudukları sayfaları görmek istedi. Kız kardeşi, temiz olmayanın Kur'an'a dokunamayacağını hatırlattı. Ömer yıkandı ve Tâhâ sûresinin ilk âyetlerini okudu. Mealen o âyetlerde, “Biz Kur'an'ı sana güçlük çekesin diye indirmedik; ancak Allah'tan korkanlara bir öğüt olarak indirdik” buyruluyordu. Rivayete göre Ömer, “Ne güzel ve ne yüce bir söz!” dedi.",
         "Bunun üzerine Habbâb saklandığı yerden çıkıp müjdeyi verdi: Peygamberimiz'in ettiği dua, Ömer hakkında kabul olmuştu. Ömer, Erkam'ın evine gitti. Kapıda Hz. Hamza ve diğer sahabîler vardı; Ömer'i kılıçlı görünce endişelendiler, ancak Hz. Hamza, “Hayır için geldiyse kabul ederiz, kötü niyetle geldiyse onu kendi kılıcıyla öldürürüz” dedi. Peygamberimiz Ömer'i içeri aldı, onu yakasından tutup, “Ey Hattâb'ın oğlu, ne için geldin?” diye sordu. Ömer, “Allah'a ve Resûlü'ne iman etmek için” dedi, kelime-i şehâdet getirdi. Orada bulunanlar yüksek sesle tekbir getirdiler.",
         "Başka bir rivayette, Ömer'in Kâbe'nin örtüsünün arkasında Peygamberimiz'i dinlediği ve Hâkka sûresini işittiği, böylece Kur'an'ın kalbine ilk girdiği anlatılır. Siyer kaynaklarında bu iki anlatım birlikte yer alır. Hangisi olursa olsun, Ömer'in hidayetinin merkezinde Kur'an'ın etkisi bulunur. Rivayete göre Ömer, daha sonra “Müslüman olduğum gün, İslâm'ı müşriklerin gözü önünde açıkça yaşamaya karar verdim” diyecek kadar cesaret kazandı.",
         "Ömer'in Müslüman olmasından sonra Müslümanlar gizlenmeyi bıraktı; Kâbe'de açıktan namaz kıldılar. Abdullah b. Mes'ûd, “Ömer Müslüman olunca İslâm'ın izzeti arttı; biz de Kâbe'de açıkça namaz kılabildik” diye anlatmıştır (Buhârî). Peygamberimiz'e göre Ömer'in Müslüman olması, ümmetin kalbine güç verdi. Ona “Fârûk” (hakkı bâtıldan ayıran) lakabı verildiği rivayet edilir.",
         "Ömer sonradan Peygamberimiz'in yakın dostlarından ve en güvendiği sahabîlerinden biri oldu; Hz. Ebû Bekir'den sonra ikinci halife seçildi. Adaleti, halkın derdini yakından takip etmesi ve sade yaşamıyla tanındı. Peygamberimiz onun hakkında, “Benden sonra peygamber gelecek olsaydı o Ömer olurdu” diye buyurmuştur (Tirmizî). Bu hadis onun dindeki makamını gösterir. Ömer'in hayatı, hidayetin bir anda bile gelebileceğini ve sert bir kalbin Kur'an'la yumuşayabileceğini anlatan en çarpıcı örneklerden biridir.",
     ],
     "dersler": ["Kalp bir anda çevrilebilir; kimseden ümit kesilmemelidir.", "Kur'an'ı dinlemek ve anlamak hidayet vesilesidir.", "Cesaret ve doğruluk, karşıdaki kişiyi bile etkiler.", "Dua, tarihi değiştirebilen bir güçtür.", "Öfke ve hata ile başlayan bir yol, samimi pişmanlıkla hayra dönebilir."]},
    {"id": "habesistan", "tur": "dini", "emoji": "⛵", "ad": "Habeşistan'a Hicret", "kaynak": "Siyer; Ahmed b. Hanbel",
     "ozet": [
         "Mekke'de İslâm'ı kabul edenlere yönelik baskı ve işkence artınca, Peygamberimiz (s.a.v.) bu zulümden korunmaları için sahabîlerine yeni bir yurt aradı. Mekke'de özellikle gücü olmayanlar, köleler ve ileri gelen ailelerin himayesinden yoksun olanlar çok eziyet çekiyordu. Peygamberimiz, ashabına, “Habeşistan'a gidin; orada kimseye zulmedilmeyen bir kral vardır” buyurdu (siyer). Habeşistan, Mekkeliler için ticaretten tanıdık bir ülkeydi ve hükümdarı Necâşî adaletiyle anılıyordu.",
         "Nübüvvetin beşinci yılında ilk grup hicret etti. Siyer kaynaklarına göre bu grup on bir erkek ve dört kadından oluşuyordu; aralarında Hz. Osman ile eşi, Peygamberimiz'in kızı Rukiyye de vardı. Peygamberimiz, Hz. Osman için, “Hz. İbrâhim ve Hz. Lût'tan sonra ailesiyle hicret eden ilk kişi odur” buyurmuştur. Bir süre sonra, Mekke'de ortam biraz yatıştı gibi görünüp geri dönenler oldu; ancak baskı yeniden artınca daha büyük bir kafile Habeşistan'a yöneldi. Bu ikinci hicretin başında Cafer b. Ebî Tâlib vardı ve kafile seksen kadar erkek ile kadınlardan oluşuyordu. Bu, İslâm'ın ilk hicretidir.",
         "Müslümanların Habeşistan'da güven içinde yaşaması Mekkeli müşrikleri rahatsız etti. Kureyş, Amr b. Âs ve Abdullah b. Ebî Rebîa'yı değerli hediyelerle Necâşî'ye gönderdi. Elçiler önce Necâşî'nin papazlarına hediyeler dağıttı ve kralın huzuruna çıkınca, onlara, “Bunlar atalarının dinini bırakıp ne sizin ne bizim dinimizde olmayan yeni bir din çıkardılar; bunları bize iade edin” demelerini istedi. Papazlar da bu görüşü destekledi.",
         "Necâşî, bir tarafı dinlemeden karar vermek istemedi ve Müslümanları huzuruna çağırdı. Müslümanlar adına Cafer b. Ebî Tâlib söz aldı ve şöyle anlattı: “Ey kral! Biz cahiliyet içinde bir halktık; put taparak, leş yiyerek, kötülük yaparak, akrabalık bağlarını koparıp komşuya eziyet ederek yaşıyorduk. Allah bize içimizden, soyunu, doğruluğunu ve güvenilirliğini bildiğimiz bir peygamber gönderdi.” Bu rivayeti Ümmü Seleme anlatır ve Ahmed b. Hanbel'in Müsned'inde yer alır; o da bu hicret kafilesindeydi.",
         "Necâşî, getirilen şeyden bir parça okumasını isteyince Cafer, Meryem sûresinin başından okudu. Necâşî o kadar ağladı ki sakalı ıslandı; çevresindeki papazlar da gözyaşlarıyla Kur'an'ı dinledi. Necâşî, “Bu da Îsâ'nın getirdiği de aynı kandilden çıkıyor” dedi ve Mekkeli elçilere dönerek, “Gidin, onları size asla teslim etmeyeceğim” dedi; hediyeleri de iade etti.",
         "Elçilerden Amr b. Âs, ertesi gün yeni bir hile aradı: “Onlara Îsâ hakkında ne düşündüklerini sorun; çünkü onlar çok farklı bir şey söylüyorlar.” Necâşî bu defa Müslümanları Hz. Îsâ konusunda sorguya çekti. Cafer, “Peygamberimiz'e inen Kur'an'a göre o Allah'ın kulu, elçisi, ruhu ve Meryem'e bırakılan kelimesidir” dedi. Rivayete göre Necâşî yerden bir çöp alıp, “Îsâ'nın durumu senin söylediğinden bu çöp kadar bile ayrı değil” dedi. Çevresindeki papazlar homurdansa da Necâşî kararını değiştirmedi.",
         "Böylece Müslümanlar Habeşistan'da güven içinde, ibadetlerini yaparak yaşadılar. Ümmü Seleme, o günleri “Biz oraya, en hayırlı komşunun yanına yerleştik; dinimizde güvende olduk, Allah'a ibadet ettik, kimse bizi incitmedi” diye aktarır. Muhacirlerden bir kısmı, Peygamberimiz Medine'de iken Hayber'in fethi sıralarında Medine'ye döndü; bu dönüşte Cafer de vardı. Peygamberimiz, “Hayber'in fethine mi, Cafer'in gelişine mi sevineceğimi bilemiyorum” buyurmuştur. Cafer daha sonra Mûte Savaşı'nda şehit oldu.",
         "Necâşî daha sonra Müslüman oldu. Vefat ettiğinde Peygamberimiz, ashabına onun öldüğünü haber verdi ve Medine'de onun için gıyâbî cenaze namazı kıldırdı (Buhârî, Müslim). Habeşistan'a hicret; dinini yaşamak için vatanından ayrılmanın, doğruyu hikmetle ve güzel dille anlatmanın ve adaletli bir yöneticiye sığınmanın örneğidir. Aynı zamanda Müslümanların Hıristiyanlarla ilk dostluk köprüsü de bu olayla kurulmuştur.",
     ],
     "dersler": ["Dinini yaşamak için gerekirse hicret etmek.", "Doğru anlatmak ve hakkı güzel biçimde savunmak.", "Adil bir yönetici zulme izin vermez.", "Kur'an'ın etkisi, yüreği olanları ağlatır.", "Hile ve baskıya karşı doğruluk ve sabırla karşılık verilir."]},
    {"id": "sumeyye", "tur": "dini", "emoji": "🌸", "ad": "Sümeyye ve Yâsir Ailesi", "kaynak": "Siyer; İbn Sa'd",
     "ozet": [
         "Mekke'de İslâm'ı ilk kabul edenlerin bir kısmı köleler, mevlâlar ve Mekke'de güçlü bir kabile koruması bulunmayan kimselerdi. Bu insanlar, müşriklerin en ağır baskılarına uğradı. Yâsir b. Âmir, eşi Sümeyye bint Hayyât ve oğulları Ammâr ile Abdullah bu ailenin ilk Müslümanlarındandı. Yâsir Yemenli idi; Mekke'ye yerleşmiş, Mahzûmoğulları'yla bağ kurmuştu. Sümeyye de Mahzûmoğulları'na bağlı bir cariye idi. Ammâr, ilk Müslüman olanlar arasında sayılır.",
         "Mahzûm kabilesi, Mekke'de Kureyş'in güçlü kollarından biriydi ve Ebû Cehil de bu koldandı. Yâsir ailesinin Müslüman olduğu anlaşılınca onlara baskı uygulandı. Siyer kaynaklarına göre bu aile, Mekke'nin tepeden kızgın kumlarında, öğle sıcağında dışarı çıkarılıp işkenceye tutuldu; zırh giydirildi, güneşin altında bırakıldı, imanlarını bırakmaları istendi. Bu, Müslümanlar için ilk büyük imtihanlardan biriydi.",
         "Peygamberimiz (s.a.v.) bu aile işkence gördüğü sırada yanlarından geçerdi ve onlara gücü yetmediği için yalnızca teselli ederdi. Rivayet edildiğine göre onlara şöyle seslendi: “Sabredin, ey Yâsir ailesi! Size vaat edilen yer cennettir.” Bu söz hem moral hem müjdeydi; aileyi dayanmaya çağırıyordu. Bu rivayet, hadis âlimlerince farklı kaynaklarda geçer ve siyer kitaplarında yaygın biçimde anılır.",
         "Ebû Cehil, Sümeyye'nin imanından dönmemesi üzerine ona hakaret etti ve rivayetlere göre onu mızrakla şehit etti. Bu sebeple Sümeyye, İslâm tarihinde ilk şehit olarak bilinir. Yâsir de ağır işkenceler sonunda vefat etti. Bu iki insan, güçlerinin yetmediği bir zulme karşı imanlarından taviz vermeden hayatlarını verdiler. Onların şehadeti, Mekke'de iman edenlerin ne kadar büyük bir bedel ödediğini gösterir.",
         "Oğulları Ammâr ise işkence dayanılmaz hâle gelince, müşriklerin istediği sözleri dilinden söylemek zorunda kaldı. Daha sonra Peygamberimiz'e gelip bunu anlattığında çok üzgündü. Peygamberimiz ona “Kalbini nasıl buluyorsun?” diye sordu. Ammâr, “İmanla huzurlu” cevabını verdi. Peygamberimiz de “Bir daha böyle zorlanırlarsa yine aynısını yap” buyurdu.",
         "Âlimler, Nahl sûresinin 106. âyetinin bu olay üzerine indiğini rivayet etmişlerdir. Mealen bu âyet, kalbi imanla dolu olduğu hâlde zorlanarak küfür sözünü söyleyen kimsenin sorumlu olmadığını, ancak kalbini küfre açanın büyük azabı hak ettiğini bildirir. Böylece İslâm, baskı altında kalan insanın durumunu hesaba katmış ve ona kolaylık tanımıştır. Bununla birlikte Sümeyye ve Yâsir gibi canını feda edenler ise yüksek bir azimet örneği göstermiştir.",
         "Ammâr, hayatı boyunca Peygamberimiz'in yanında yer aldı; Bedir'e ve sonraki savaşlara katıldı. Mescid-i Nebevî'nin inşasında çok çalıştığı için, Peygamberimiz'in “Ammâr'ı isyancı bir grup öldürecek” buyurduğu rivayet edilir (Buhârî). Ammâr, çok yaşlandığı hâlde Sıffîn Savaşı'nda şehit düştü (hicri 37).",
         "Mekke'de kabilesi ve koruyucusu olmayan müslümanlar, Kureyş'in güçlü kişilerine karşı savunmasızdı. Hz. Ebû Bekir, Bilâl-i Habeşî gibi bazı köleleri satın alıp azat etti; fakat Yâsir ailesi bu tür bir kurtuluşa erişemedi. Bu yüzden onlar, ilk dönemin acılarına en çok dayanan örneklerden oldular. Peygamberimiz onlara yalnız müjde verebiliyordu; ancak bu müjde, aileye dayanma gücü kazandırdı.",
         "Ammâr'ın hikâyesi, sadece işkence görmekle değil, aynı zamanda sonradan duyduğu vicdan azabıyla da öğreticidir. Onun üzüntüsü, imanın kalpte yaşandığını ve sözün zorla söylendiğinde bile insanın içinde bir huzursuzluk bırakabileceğini gösterir. Peygamberimiz ise ona hem teselli hem de dinî bir ruhsat vermiştir. Ammâr, hayatının geri kalanında bu imanını sürdürerek Bedir ve sonraki savaşlarda yer aldı.",
         "Sümeyye ve Yâsir ailesi, Müslümanların ilk dönemde yaşadığı acıların sembolü olmuştur. Onların sabrı sayesinde bugün İslâm'ın ulaştığı yer, bu fedakârlıkların bedeliyle kazanılmıştır. Rahat ve güvenli bir ortamda iman edebilmenin değeri, bu hikâyeyi okuyunca daha iyi anlaşılır.",
     ],
     "dersler": ["İman uğruna sabretmek en büyük şereflerdendir.", "Zulme boyun eğmemek, hakkı korumak mü'minin görevidir.", "Zor altında kalan kimseye Allah kolaylık tanımıştır; kalbin imanı esastır.", "Kardeşlerin acısına ortak olmak ve onlara umut vermek Peygamber ahlâkındandır.", "Şehitlerin ve sabredenlerin mükâfatı cennettir."]},
    {"id": "musab", "tur": "dini", "emoji": "🎒", "ad": "Mus'ab b. Umeyr", "kaynak": "Siyer; Buhârî",
     "ozet": [
         "Mus'ab b. Umeyr, Kureyş'in Abdüddâroğulları koluna mensup, Mekke'nin en yakışıklı, en şık ve en ilgi gören gençlerinden biriydi. Annesi Hunâs bint Mâlik varlıklı bir kadındı ve oğlunu çok severdi. Kaynaklarda Mus'ab'ın en güzel giysileri giydiği, en hoş kokuları sürdüğü, Mekke'de onun gibi nazlı büyüyen az genç bulunduğu anlatılır. Rivayete göre Mekke'de onun giydiği ayakkabıyı giyen bile az olurdu.",
         "Peygamberlik geldikten sonra Mus'ab, Peygamberimiz (s.a.v.)'in Safâ yakınındaki Erkam'ın evinde yaptığı toplantılarda Kur'an'ı dinledi ve Müslüman oldu. Önce bunu ailesinden gizledi. Fakat bir gün namaz kılarken görülünce haber annesine ulaştı. Annesi ve yakınları onu bir süre alıkoydu, baskı yaptı; bu zorluğa rağmen Mus'ab dininden dönmedi. Siyer kaynaklarına göre annesi onu evden çıkarırken desteğini de kesti; Mus'ab ise o güne kadar alıştığı konforu bırakmayı göze aldı.",
         "Mus'ab, Mekke'de müşriklerin baskısı artınca Habeşistan'a hicret eden Müslümanlar arasında yer aldı. Daha sonra Mekke'ye döndüğü ve yeniden zorluk çektiği anlatılır. Sahabîler onun nasıl değiştiğini görüyordu: bir zamanlar ipek ve nefis kumaşlar giyen genç, artık yamalı bir giysiyle dolaşıyor, bundan hiç şikâyet etmiyordu. Peygamberimiz bir gün onun üzerindeki eski elbiseyi görünce gözleri doldu ve onun eski hâlini hatırladığı rivayet edilir.",
         "Mekke'de müşriklerin baskısı sürerken Medine'den hac için gelen bir grup Müslüman oldu ve bir sonraki yıl tekrar gelmek üzere ayrıldı (Birinci Akabe Biatı). Bu kişiler Medine'ye dönerken kendilerine Kur'an ve dini öğretecek birini istediler. Peygamberimiz bu iş için Mus'ab'ı seçti. Seçimin nedeni açıktı: Mus'ab Kur'an'ı iyi biliyor, ahlâkı güzel, kişiliği sakin ve ikna edici biriydi. Kaynaklarda ona “Mukri”, yani Kur'an okutan denir.",
         "Mus'ab, Medine'de Es'ad b. Zürâre'nin evinde misafir oldu. Ensâr'a Kur'an okuttu, namaz kıldırdı, insanlara İslâm'ı sade ve nazik bir dille anlattı. Rivayete göre Evs kabilesinin önderlerinden Sa'd b. Muâz, Es'ad ile Mus'ab'ın kabilesinde faaliyet göstermesinden rahatsız oldu ve Useyd b. Hudayr'ı onları uzaklaştırması için gönderdi. Useyd öfkeyle geldi, fakat Mus'ab ona “Otur, dinle; hoşuna giderse kabul et, hoşuna gitmezse bırakırız” dedi. Useyd Kur'an'ı dinleyince Müslüman oldu; sonra Sa'd da aynı yolla İslâm'a girdi. Bu iki önderin Müslüman olmasının ardından Evs kabilesinin büyük bölümü kısa sürede iman etti.",
         "Böylece bir yıl içinde Medine'de neredeyse her evde İslâm konuşulur oldu. Sonraki hac mevsiminde yetmiş üç erkek ve iki kadından oluşan Medineli bir heyet Akabe'de Peygamberimiz'e biat etti (İkinci Akabe Biatı). Mus'ab da bu heyetle Mekke'ye geldi. Bu biat, Peygamberimiz'in ve Müslümanların Medine'ye hicretinin yolunu açtı. Mus'ab'ın sakin ve sabırlı tebliği, kılıçla değil güzel sözle kazanılmış büyük bir başarıydı.",
         "Hicretten sonra Mus'ab Medine'de yaşadı. Bedir'de Muhacirlerin sancağını taşıdığı, Uhud'da da (hicretin üçüncü yılı) Müslüman ordusunun sancaktarlığını yaptığı anlatılır. Uhud'da savaş sertleşip Müslümanların safları bozulunca Mus'ab sancağı bırakmadı; rivayete göre sağ elini, sonra sol elini kaybetti, sancağı göğsüyle ve kollarıyla korumaya çalıştı ve şehit düştü. Savaş sonrasında Peygamberimiz onun cesedinin başında durdu ve mealen “Mü'minler içinde Allah'a verdikleri sözde sadakat gösteren erler vardır” (Ahzâb, 23) âyetini okudu.",
         "Mus'ab'ın Medine'deki çalışması, Peygamberimiz'in hicretinden önce şehrin hazırlanmasını sağladı. İnsanlar onun sayesinde Kur'an'ı ezberliyor, namazı öğreniyor, kabileler arasındaki eski düşmanlıkların yerine kardeşlik fikri yeşeriyordu. Rivayete göre Medine'de kılınan ilk Cuma namazını da onun kıldırdığı anlatılır. Peygamberimiz Medine'ye geldiğinde bu şehir onu açık bir kalple karşılamaya hazırdı; bunda Mus'ab'ın bir yıllık emeğinin büyük payı vardı.",
         "Mus'ab'ın hayatındaki dönüşüm, İslâm'ın insanın değerini mal ve makamla değil, imanı ve ahlâkıyla ölçtüğünü gösterir. Bir zamanlar kokularla anılan genç, sonunda kefeni bile yetmeyen bir şehit olarak anıldı. Fakat onun adı bugün hâlâ saygıyla ve rahmetle anılıyor.",
         "Habbâb b. Eret'in Buhârî'de geçen anlatımına göre Mus'ab, şehit olduğunda geride bir hırkadan başka bir şey bırakmamıştı. Başını örttüklerinde ayakları, ayaklarını örttüklerinde başı açıkta kalıyordu. Peygamberimiz başının örtülmesini, ayaklarının üzerine ise izhir otu konulmasını emretti. Bir zamanlar Mekke'nin en zengin gençlerinden olan Mus'ab, imanı için her şeyi geride bırakmış; ahirete bir kefen bile tam olmayan kumaşla göçmüştü. Onun hayatı, imanın dünyalıktan ve konfordan üstün olduğunu bize hatırlatır.",
     ],
     "dersler": ["Dünya rahatı imandan üstün değildir; iman uğruna fedakârlık edilir.", "Güzel ahlâk ve nazik üslup, kalpleri kılıçtan daha çok kazanır.", "Tebliğde sabırlı olmak ve karşıdakini dinlemek, sonucu değiştirir.", "Gençlik, ilim ve güzel ahlâkla birleşince toplumlar için büyük hayra vesile olur.", "Emaneti ve görevi, canı pahasına da olsa sonuna kadar korumak gerekir."]},
    {"id": "kabehakem", "tur": "dini", "emoji": "🪨", "ad": "Hacerülesved ve Hakemlik", "kaynak": "Siyer (İbn İshak)",
     "ozet": [
         "Peygamberimiz (s.a.v.) otuz beş yaşlarındayken, henüz peygamberlik gelmemişti. Kâbe, İbrâhim (a.s.) ve İsmâil (a.s.) tarafından kurulmuş mübarek bir yapıydı; ancak zamanla harap olmuştu. Siyer kaynaklarına göre yapı sel baskınlarından zarar görmüş, duvarları çatlamış, üstü açık kalmıştı. Bir de Kâbe'nin içindeki hazineye yönelik bir hırsızlık olayı ve çıkan bir yangın, Kureyşlilerin onarım kararını hızlandırdı.",
         "Kureyşliler yıkıma girişmeden önce çekindiler. Rivayete göre ilk adımı Velîd b. Muğîre attı; “Allah'ım, bizim niyetimiz hayırdır” diye dua ederek duvarın bir köşesini söktü. Halk bir gece bekledi; başına bir şey gelmediğini görünce herkes yıkıma katıldı. İnşaat için Mekke'ye gelmiş bir Rum marangoz ve usta olan Bâkûm'dan yararlanıldığı da siyer kaynaklarında anlatılır. Kâbe'nin yapımı kabileler arasında bölüştürüldü; her kabile bir duvarın yapımını üstlendi. Helâl kazançla yetinmek için haram ve şüpheli paranın bu işe karıştırılmaması kararlaştırıldı; bu yüzden toplanan para yetmedi.",
         "Peygamberimiz de diğer Mekkeliler gibi bu çalışmaya katıldı ve taş taşıdı. Buhârî'de Câbir b. Abdullah'tan gelen bir rivayete göre amcası Abbâs ile birlikte taş taşırken Abbâs, ona izârını omzuna koymasını söylemişti; bunu yapınca Peygamberimiz yere düşmüş, gözleri göğe dikilmiş ve “İzârım! İzârım!” diyerek hemen örtünmüştür. Bu, onun daha gençliğinden itibaren hayâ ve edeple korunduğunu gösteren bir hatıra olarak anılır.",
         "Duvarlar Hacerülesved'in yerleştirileceği yüksekliğe gelince büyük bir anlaşmazlık çıktı. Her kabile, bu mübarek taşı yerine koyma şerefini kendisinin kazanması gerektiğini düşünüyordu. Tartışma öyle büyüdü ki kabileler birbirine karşı silaha sarıldı. Rivayete göre Abdüddâr oğulları kan dolu bir kaba ellerini daldırarak ölünceye kadar savaşma sözü verdi; Adî oğulları da onlara katıldı. Siyer kaynakları bu gerginliğin dört beş gün sürdüğünü, Mekke'de büyük bir iç savaş ihtimalinin belirdiğini aktarır.",
         "Kureyş'in en yaşlılarından Ebû Ümeyye b. Muğîre, kritik bir teklifle ortaya çıktı: Mescid'in kapısından ilk girecek kişi aralarında hakem olsun. Bu teklif herkesçe kabul edildi. Herkes beklerken kapıdan ilk giren kişi Muhammed (s.a.v.) oldu. Onu görünce, “Bu Emîn'dir, ona razıyız; bu Muhammed'dir” dediler. Daha peygamber olmadan, Mekkelilerin en çetin anlaşmazlıkta bile ona güvenmesi, onun karakterinin bir tezkiyesidir.",
         "Peygamberimiz sorunu dinledi ve bir örtü getirtti. Hacerülesved'i kendi eliyle örtünün ortasına koydu. Sonra her kabilenin ileri gelenlerine örtünün bir ucundan tutmalarını, taşı birlikte kaldırmalarını söyledi. Taş yerleştirileceği yere gelince onu kendi eliyle alıp duvardaki yerine koydu. Böylece hiçbir kabile “taşı biz koyduk” diyerek diğerlerini küçük düşürmedi; herkes bu şerefe ortak oldu ve kan dökülmesi önlendi.",
         "Bu çözüm, basit görünse de derin bir hikmet taşır: Peygamberimiz tarafların hiçbirini haksız çıkarmadı, kimseyi dışarıda bırakmadı ve ihtilafın kaynağı olan “şeref payı”nı herkese dağıttı. Taşı kendisi yerine koyması ise hakemin bir şekilde sürecin sonunu bağlaması gerektiğini, ortada karar vericinin de bulunması gerektiğini gösterir. Mekkeliler onun akıl ve adaletine hayran kaldı; “el-Emîn” sıfatı bu olaydan sonra daha da pekişti.",
         "Yapımın sonunda maddi imkân yetmediği için Kâbe'nin kuzeyindeki Hatîm kısmı, yani İbrâhim temellerine ait bir bölüm, dışarıda bırakıldı ve kısa bir duvarla çevrildi. Kapı da yerden yüksek tutuldu; böylece Kureyş, kimi içeri alacağını kendi belirleyebilecekti. Buhârî ve Müslim'deki bir hadise göre Peygamberimiz sonradan Hz. Âişe'ye, kavmi cahiliyetten yeni çıkmış olmasaydı Kâbe'yi İbrâhim temelleri üzerine yeniden kurar ve Hatîm'i içine katardı, buyurmuştur. Hatîm'in bugün de Kâbe'nin bir parçası sayılması bu yüzdendir.",
         "Olay, Kur'an'da geçmese de Peygamberimiz'in peygamberlik öncesi hayatına ışık tutar. Allah Teâlâ, Kur'an'da onun için mealen, “Andolsun, sizin için Allah'ın elçisinde güzel bir örnek vardır” buyurur (Ahzâb, 21). Peygamberimiz'in bu güzel örnekliği vahiyden önce de görülüyordu: dürüstlük, hakkaniyet ve herkesi kucaklayan bir çözüm bulma yeteneği.",
     ],
     "dersler": ["Adalet ve hikmet kavgayı önler; akıllıca bir çözüm kan dökülmesini engeller.", "Güvenilir olmak itibar kazandırır; Mekkeliler ona peygamberlikten önce de “el-Emîn” dedi.", "Ortak paydada buluşmak, herkesi onurlandıran çözüm üretir.", "Anlaşmazlıkta sakinlik ve akıl yol gösterir.", "Hayâ ve edep, gençlikten itibaren korunması gereken değerlerdir."]},
    {"id": "bedevi", "tur": "dini", "emoji": "🕌", "ad": "Mescitte Bevleden Bedevi", "kaynak": "Buhârî, Müslim",
     "ozet": [
         "Medine'de Mescid-i Nebevî, Müslümanların yalnız ibadet yeri değil; öğrenme, danışma ve toplanma merkeziydi. Peygamberimiz (s.a.v.) çoğu zaman burada sahabîleriyle birlikte otururdu. Bu olay, Enes b. Mâlik'in rivayetiyle Buhârî ve Müslim'de anlatılır. Adamın adı kaynaklarda geçmez; yalnızca bir bedevi, yani çölde yaşayan bir Arap olduğu belirtilir.",
         "Bir gün Peygamberimiz sahabîlerle mescitte otururken şehir dışından gelen bu bedevi mescide girdi ve bir köşede bevletmeye başladı. Adam İslâm'ı yeni tanımıştı; çölde yaşadığı için mescidin hürmetini ve edeb kurallarını henüz bilmiyordu. Üstelik bu davranışı, ona kötülük etmek için değil, bilgisizlikten yapıyordu.",
         "Orada bulunan sahabîler bu manzara karşısında çok rahatsız oldular. Rivayette sahabîlerin “Dur, dur!” anlamında sözler söyleyerek adama doğru yöneldikleri anlatılır. Onların bu tepkisi, mescide duydukları saygıdan kaynaklanıyordu. Ancak Peygamberimiz onları durdurdu ve “Sözünü kesmeyin, bırakın onu” buyurdu. Sahabîler de Peygamberimiz'in emri üzerine beklediler.",
         "Bu emrin hikmeti şuydu: Adam yarıda kesilirse bevl hem mescidin başka yerlerine bulaşacak, hem de adam zarar görebilecek veya hasta olabilecekti. Ayrıca korkup kaçarsa İslâm'a ve Müslümanlara karşı kötü bir izlenim taşıyacaktı. Âlimler, burada küçük zararı önlemek için daha büyük zararın göze alınmaması gerektiğini, yani iki zarardan hafifinin tercih edildiğini vurgularlar.",
         "Adam işini bitirince Peygamberimiz bir kova su getirtti ve bevlin üzerine dökülmesini emretti. Böylece hem mescit temizlendi hem de iş yumuşak bir şekilde çözüldü. Ardından adamı yanına çağırdı ve ona nazik bir dille, mealen, bu mescitlerin bevl ve pislik için olmadığını, Allah'ı anmak, namaz kılmak ve Kur'an okumak için yapıldığını açıkladı. Hiç azarlamadı, hakaret etmedi.",
         "Peygamberimiz bu olayda sahabîlere bir de ilke bildirmiştir: “Siz kolaylaştırıcı olarak gönderildiniz, zorlaştırıcı olarak gönderilmediniz” (Buhârî). Bu söz, İslâm'ın insanlara öğreti ve tebliğ yöntemini özetler: önce kolaylaştırmak, müjdelemek; sonra öğretmek; sertlikten ve nefret ettirmekten uzak durmak.",
         "Ebû Hureyre'nin rivayetinde adamın daha sonra namaz kılıp “Allah'ım, beni ve Muhammed'i bağışla, bizimle birlikte başka kimseyi bağışlama” diye dua ettiği geçer. Peygamberimiz buna gülümseyerek, mealen “Allah'ın geniş olan rahmetini daralttın” buyurdu. Buradan hem adamın bilgisizliği hem de Peygamberimiz'in onu azarlamadan, doğru bilgiyi sakin biçimde vermesi anlaşılır.",
         "Bu olayın bir başka yönü, toplumda otorite ve rehberlik ilişkisini gösterir. Sahabîler yanlış gördükleri bir davranışı hemen düzeltmek istedi; niyetleri iyiydi. Fakat Peygamberimiz, iyi niyetin tek başına yeterli olmadığını, doğru zamanda ve doğru yöntemle müdahale gerektiğini öğretti. Burada eğitimde önce zararı en aza indirmek, sonra anlayışla öğretmek ilkesi görülür. Bir başka rivayette Peygamberimiz, “Kolaylaştırın, zorlaştırmayın; müjdeleyin, nefret ettirmeyin” buyurmuştur (Buhârî, Müslim).",
         "Mescidin temizliği ve hürmeti İslâm'da önemlidir; Peygamberimiz bunu bir kenara bırakmadı, kısa sürede suyla yıkatarak düzeltti. Yani hem bir kural ihlal edilmişti hem de bu, ceza yerine öğretimle karşılandı. Bugün de mescitlere ve toplumun ortak alanlarına özen göstermek, ama hata yapan insanlara nazikçe yaklaşmak bu olaydan çıkan iki dengeli derstir.",
         "Bu hikâyede Peygamberimiz'in öğretici yönü açıkça görülür. Bilgisiz bir insana bağırmak, onu utandırmak veya kovmak yerine önce sabretmiş, sonra sorunu gidermiş, daha sonra da güzel sözle doğruyu anlatmıştır. Sonuç olarak adam hatasından dönmüş, mescidin kutsiyetini öğrenmiş ve kalbi İslâm'a ısınmıştır. Bu olay günümüzde de, bilmeden hata yapan insanlara karşı bir davranış ölçüsü olarak anılır.",
     ],
     "dersler": ["Bilmeden hata yapan kişiye yumuşak davranmak, doğruyu öğretmenin en etkili yoludur.", "Sertlik insanları uzaklaştırır; kolaylaştırmak ve müjdelemek esastır.", "İki zarar karşısında küçüğü göze alarak büyüğü önlemek gerekir.", "Hatayı hemen düzeltmek kadar, düzeltirken kalp kırmamak da önemlidir.", "Mescitlerin temizliği ve hürmeti, Müslümanın sorumluluğudur."]},
    {"id": "zeyd", "tur": "dini", "emoji": "🏠", "ad": "Zeyd b. Hârise", "kaynak": "Siyer; Buhârî",
     "ozet": [
         "Zeyd b. Hârise, Kelb kabilesinden bir çocuktu. Rivayete göre sekiz yaşlarında iken annesi Su'dâ ile birlikte onun akrabalarını ziyarete giderken bir kabile saldırısında esir düşürüldü ve Mekke'ye getirilerek köle olarak satıldı. Hz. Hatice'nin yeğeni Hakîm b. Hızâm onu satın aldı, halasına hediye etti; Hz. Hatice de Zeyd'i Peygamberimiz (s.a.v.)'e bağışladı. Peygamberimiz onu çocuk gibi gördü, ona şefkatle davrandı ve daha peygamberlik gelmeden önce azat etmiş olduğu yönünde rivayetler de vardır.",
         "Zeyd'in ailesi onu yıllarca aradı. Babası Hârise çok üzülmüş, kaybolan oğlu için şiirler söylemişti. Bir gün hacca gelen Kelb kabilesinden bazı kişiler, Mekke'de Zeyd'i gördüler ve ailesine haber verdiler. Bunun üzerine babası Hârise ile amcası Ka'b, fidye hazırlayarak Mekke'ye geldiler. Peygamberimiz'e giderek, “Ey Abdülmuttalib'in oğlu, fidyesini ne istersen verelim; oğlumuzu bize ver” dediler.",
         "Peygamberimiz, onların bu isteğine karşılık, “Zeyd'e sorun; sizinle gitmek isterse fidyesiz götürün, kalmak isterse kimse ona karışamaz” buyurdu. Zeyd çağrıldı; babasını ve amcasını tanıdı. Ona kimlerin geldiği soruldu, o da “Bu benim babam, bu da amcamdır” dedi. Peygamberimiz, “Beni de tanıyorsun; sen karar ver” dedi.",
         "Zeyd, ailesiyle gitmeyi değil, Peygamberimiz'in yanında kalmayı seçti ve “Ben Resûlullah'ı hiç kimseye tercih etmem; o bana hem baba hem amca yerindedir” dedi. Babası şaşırdı, “Ey Zeyd, köleliği özgürlüğe, baban ve amcana mı tercih ediyorsun?” diye sordu. Zeyd, “Evet; bu adamda öyle bir şey gördüm ki onu hiçbir şeye değişmem” cevabını verdi. Bu karar, bir kölenin efendisine duyduğu güven ve sevgiyi gösterir.",
         "Bunun üzerine Peygamberimiz, Zeyd'in elinden tutup Kâbe yakınında Kureyşlilere, “Şahit olun, Zeyd benim oğlumdur; ben ona varisim, o da bana” diye ilan etti. Zeyd'in babası ve amcası bu durumdan memnun ayrılıp memleketlerine döndüler. O günden sonra Zeyd, “Zeyd b. Muhammed” diye anılırdı.",
         "Daha sonra Ahzâb sûresinde evlâtlıkların gerçek evlât sayılmayacağı bildirildi ve mealen “Onları babalarının adıyla çağırın” (Ahzâb, 5) emri geldi. Bunun üzerine Zeyd yine “Zeyd b. Hârise” diye anılmaya başlandı. Kur'an'da adıyla anılan tek sahabî Zeyd'dir (Ahzâb, 37). Bu âyet, Zeyd ile Zeyneb bint Cahş'ın evliliğinin sona ermesi ve ardından Peygamberimiz'in Zeyneb ile evlenmesi sebebiyle, evlatlığın eşiyle evlenmenin cevazını açıklar.",
         "Zeyd, İslâm'a ilk girenlerdendi; Hz. Hatice, Hz. Ali ve Hz. Ebû Bekir ile birlikte ilk Müslümanlar arasında sayılır. Peygamberimiz ona derin bir sevgi duyuyordu; sahabîler ona “Resûlullah'ın sevgilisi” derlerdi. Peygamberimiz Zeyd'e “Sen bizim kardeşimiz ve dostumuzsun” buyurduğu rivayet edilir (Buhârî). Hz. Âişe'ye göre Peygamberimiz, Zeyd'i hangi orduya göndermişse onun başına komutan yapmıştır.",
         "Zeyd'in hikâyesi, Peygamberimiz'in köleye ve evlâtlığa bakışının çok güzel bir örneğidir. O dönemde köleler mal sayılırdı; Peygamberimiz ise Zeyd'i en yakınına koydu, onu özgür kıldı, evlât edindi ve ona sevgiyle muamele etti. Zeyd de bu iyiliğe sadakatle karşılık verdi. Peygamberimiz sonradan Zeyd'in evliliklerini düzenledi; Hz. Zeyneb ile evliliği kısa sürdü ve ayrıldılar. Ardından Peygamberimiz Zeyneb ile evlendi; bu, evlatlığın gerçek oğul olmadığı hükmünü uygulamalı olarak gösterdi.",
         "Zeyd'in oğlu Usâme, Peygamberimiz tarafından çok sevildi; “Sevgili'nin oğlu” diye anıldı. Peygamberimiz vefatından önce Usâme'yi Bizans üzerine gidecek bir ordunun başına atadı. Zeyd'in sevgisi ve sadakati, ailesi boyunca sürdü.",
         "Hicretin sekizinci yılında Mûte Seferi'nde Peygamberimiz ordunun komutanlığını Zeyd'e verdi ve onun şehit olması hâlinde Ca'fer b. Ebû Tâlib'in, o da şehit olursa Abdullah b. Revâha'nın komutayı alacağını bildirdi (Buhârî). Zeyd, Mûte'de sancağı elinde tutarak şehit düştü. Oğlu Usâme sonradan Peygamberimiz tarafından komutan atandı. Zeyd'in hayatı, sevgi ve sadakatin kan bağından daha güçlü olabileceğini gösterir.",
     ],
     "dersler": ["Sevgi ve güven bağı, kan bağından daha güçlü olabilir.", "İyi davranış, esaretteki kalbi bile kazanır.", "Hakkı bulan kimse onu dünya rahatlığına tercih eder.", "Adalet ve merhamet, insanı gerçek anlamda özgürleştirir.", "İslâm, insanların değerini soyla değil, imanla ve ahlâkla ölçer."]},
    {"id": "suheyb", "tur": "dini", "emoji": "💎", "ad": "Süheyb-i Rûmî ve Malı", "kaynak": "Siyer; Hâkim",
     "ozet": [
         "Süheyb b. Sinân, Mûsul yakınlarında Arap kökenli bir ailenin çocuğuydu; babası Bizans adına çalışıyordu. Küçükken esir düşüp Rumlar arasında büyüdü, sonra köle olarak satılıp Mekke'ye getirildi. Rumlar arasında büyüdüğü için “Rûmî” diye anılır. Mekke'de ticaret yaparak epey mal biriktirdi ve özgürlüğüne kavuştu. Siyer kaynaklarında, sarışın, uzunca konuşmayan ve Arapçayı biraz Rum ağzıyla konuşan biri olarak tarif edilir.",
         "İslâm'ın ilk dönemlerinde iman edenlerden olup işkence gördü. Rivayete göre Ammâr b. Yâsir ile birlikte Erkam'ın evinde Peygamberimiz (s.a.v.)'in huzuruna çıkıp Müslüman oldu. Mekke'nin ileri gelenleri onun gibi kimsesiz Müslümanlara eziyet etti; Süheyb ise bunlara sabretti, aşağılamalar karşısında dininden vazgeçmedi.",
         "Peygamberimiz Medine'ye hicret ettikten sonra Süheyb de hicret etmek istedi. Ancak Mekkeliler izin vermedi. Siyer kaynaklarında şöyle anlatılır: “Sen bize geldiğinde bir şeyin yoktu, burada malını kazandın; malınla birlikte gidemezsin.” Süheyb, “Malımı bırakırsam beni serbest bırakır mısınız?” diye sordu. Onlar da bunu kabul etti. Süheyb bütün malını onlara bıraktı ve Medine'ye yöneldi. Rivayete göre mallarının yerini de onlara tarif etti.",
         "Hâkim ve diğer kaynaklarda anlatıldığına göre, Süheyb Kuba'ya ulaştığında Peygamberimiz onu uzaktan görüp, “Alışveriş kârlı oldu, Ebû Yahyâ! Alışveriş kârlı oldu!” diye üç kez buyurdu. Süheyb, “Ya Resûlallah, bunu sana Cebrâil söylemiş olmalı; benden başka kimse bunu bilmiyor” dedi. Peygamberimiz ona hicret sırasında yaşadığı yolculuğu ve fedakârlığı kutladı, Allah'ın bu alışverişi kabul ettiğini müjdeledi. Süheyb'in künyesi “Ebû Yahyâ”dır.",
         "Âyet mealen şöyledir: “İnsanlar arasında öyleleri vardır ki, Allah'ın rızasını kazanmak için kendini feda eder. Allah da kullarına çok şefkatlidir” (Bakara, 207). Bazı müfessirler bu âyetin Süheyb hakkında indiğini rivayet eder. Bazıları ise hicret gecesi Hz. Ali'nin Peygamberimiz'in yatağında yatmasıyla ilgili olduğunu, başka bazıları da Allah yolunda canını ortaya koyan her mü'min hakkında indiğini söylemiştir. Dolayısıyla bu konuda farklı rivayetler vardır; âyet genel olarak Allah rızası için canını ve malını feda eden herkesi kapsar.",
         "Süheyb'in bu fedakârlığı, aslında sadece bir ticaret kaybı değil, bir yerin ve bir hayatın bırakılmasıydı. Mekke'de yıllarca çalışıp biriktirdiği her şeyi tek hamlede terk etti. Ancak onun gözünde asıl kâr, Peygamberimiz'in yanında yaşamak ve Allah'ın rızasını kazanmaktı. Müslim'in rivayet ettiği bir hadiste Süheyb'in naklettiği üzere Peygamberimiz, “Mü'minin işi ne şaşırtıcıdır; onun her işi hayırdır; bu, mü'minden başkasında yoktur: Başına bir iyilik gelirse şükreder, bu onun için hayır olur; bir sıkıntı gelirse sabreder, bu da onun için hayır olur” buyurmuştur.",
         "Süheyb, Medine'de de cömertliğiyle tanındı; mal biriktirmedi, yoksullara yedirmeye devam etti. Yemek yedirme konusunda öyle titizdi ki, Hz. Ömer bir defasında bunu fazla bulup ona nasihat etmiştir. Bedir dâhil bütün gazalara Peygamberimiz'le birlikte katıldığı rivayet edilir.",
         "Süheyb'in hayatı, kimliğiyle de ilgi çekicidir. Rumlar arasında büyümüş, Araplar arasında köle olmuş, sonra tüccar ve Müslüman olmuştur. Irkı, dili ve geçmişi onu Peygamberimiz'in sevgisinden alıkoymadı. Peygamberimiz, “Süheyb Rumların öncüsüdür” buyurarak Müslüman olan her halkın İslâm'a katkısını yüceltmiştir; Selmân-ı Fârisî ve Bilâl-i Habeşî ile birlikte anılması, İslâm'ın ırk ve soy ayrımı gözetmeyen evrensel yapısını hatırlatır.",
         "Hz. Ömer yaralandığında, kendisinden sonraki halifeyi belirleyecek şûra toplanana kadar namazı kıldırma görevini ona vermiştir; bu da ona duyulan güveni gösterir. Hicretin 38. yılında Medine'de vefat etti. Süheyb'in hikâyesi, dünya malının geçici, Allah rızasının ise baki olduğunu hatırlatan en etkili örneklerden biridir.",
     ],
     "dersler": ["Dinin için mal feda edilir; fedâkârlık kaybettirmez.", "Hak karşılığı kaybolmaz, Allah daha hayırlısını verir.", "Dünya malı, bir gün bırakılacak bir emanettir.", "Allah rızası için yapılan fedâkârlık ödüllendirilir.", "Cömertlik, kazanılan nimetin şükrünü eda etmenin bir yoludur."]},
    {"id": "bedir", "tur": "dini", "emoji": "⚔️", "ad": "Bedir Savaşı", "kaynak": "Enfâl, 5-19; Âl-i İmrân, 123-126; siyer",
     "ozet": [
         "Bedir Savaşı, hicretin ikinci yılında, Ramazan ayının on yedinci günü yapıldı ve Müslümanların ilk büyük savaşıdır. Mekke'de Müslümanlara yapılan baskı ve mallarına el konulması sebebiyle Muhâcirler yurtlarından ve mallarından edilmişlerdi. Ebû Süfyân'ın idaresinde Şam'dan dönen büyük bir Kureyş ticaret kervanı Medine yakınlarından geçecekti. Peygamberimiz (s.a.v.) bu kervanı takip etmek için çıktı. Ebû Süfyân durumu fark edip yön değiştirdi, kervanı kurtardı ve Mekke'den yardım istedi. Bunun üzerine Ebû Cehil önderliğinde yaklaşık bin kişilik bir ordu yola çıktı.",
         "Müslümanların sayısı yaklaşık 313'tü; yanlarında yetmiş kadar deve ve iki üç at vardı. Peygamberimiz yolda, çıkılan şeyin bir kervan olmadığını, güçlü bir orduyla karşılaşacaklarını öğrendi ve sahabîlerle istişare etti. Hz. Ebû Bekir ve Hz. Ömer güzel sözler söyledi; Mikdâd b. Amr, “Biz Mûsâ'nın kavmi gibi ‘Git sen ve Rabbin savaşın, biz burada oturacağız’ demeyiz; sen ve Rabbin savaşın, biz de seninle savaşırız” dedi (Buhârî). Ensâr adına Sa'd b. Muâz da, “Seni doğru bildik, sana biat ettik; bizi nereye götürürsen seninle geliriz; denize girsen seninle gireriz” karşılığını verdi. Enfâl sûresi, bu sırada bir grubun savaş fikrinden hoşlanmayıp korku duyduğunu da bildirir.",
         "Kureyş ordusu Bedir kuyularının yakınında konaklayınca, Müslümanlar su kaynaklarına en yakın yerde mevzilendi. Rivayete göre Hubâb b. Münzir, konumun daha uygun olması için kuyuların düşman tarafında kalmaması gerektiğini söylemiş ve Peygamberimiz bu öneriyi kabul etmiştir. Savaşın arifesinde yağmur yağdı; Müslümanların bulunduğu yerde toprak sertleşti, düşmanın olduğu yer ise çamur oldu. Enfâl sûresi (11. âyet) bu yağmuru ve Müslümanları saran huzur verici uykuyu bir lütuf olarak zikreder.",
         "Savaş öncesi gece Peygamberimiz sabaha kadar namaz kıldı ve dua etti. Hz. Ömer'in rivayetinde Peygamberimiz ellerini kaldırıp, “Allah'ım, bana verdiğin sözü yerine getir. Allah'ım, bu küçük topluluğu helâk edersen yeryüzünde sana ibadet eden kalmayacak” diye yakardı, öyle ki omzundan ridâsı düştü. Hz. Ebû Bekir ridâyı omzuna koyup, “Yeter ya Resûlallah, Allah vaadini yerine getirecek” dedi (Müslim). Bunun üzerine âyet indi: Mealen, Allah Müslümanlara ardı ardına gelen bin melekle yardım edeceğini bildirdi (Enfâl, 9).",
         "Cuma günü savaş başladı. Önce Kureyş'in ileri gelenlerinden Utbe, Şeybe ve Velîd teke tek dövüşe çağırdı; karşılarına Hz. Hamza, Hz. Ali ve Ubeyde b. Hâris çıktı. Sonra genel çarpışma başladı. Peygamberimiz bir avuç çakıl alıp düşmana doğru savurdu; Enfâl sûresi bu olayı, mealen “Attığın zaman sen atmadın, fakat Allah attı” (Enfâl, 17) diyerek hatırlatır. Kısa sürede Müslümanlar zafer kazandı. Ebû Cehil de bu savaşta öldü. Müşriklerden yetmiş kadarı öldürüldü, yetmiş kadarı esir alındı. Müslümanlardan ise on dördü şehit oldu: altısı Muhâcir, sekizi Ensâr'dandı.",
         "Savaştan sonra ölen müşrik ileri gelenlerinin cesetleri bir kuyuya atıldı. Peygamberimiz ertesi gün kuyunun başında durup, “Rabbinizin size vaad ettiğini gerçek buldunuz mu? Ben Rabbimin bana vaad ettiğini gerçek buldum” diye seslendi (Buhârî). Sahabîler “Ölülere mi söylüyorsun?” deyince, “Onlar benim söylediğimi sizden daha iyi duyuyorlar, fakat cevap veremiyorlar” buyurdu.",
         "Esirler konusunda Peygamberimiz sahabîlerle istişare etti. Hz. Ebû Bekir fidye alınıp serbest bırakılmalarını, Hz. Ömer ise onların öldürülmesini önerdi. Peygamberimiz fidyeyi tercih etti. Enfâl sûresinin 67-68. âyetleri bu karar konusunda uyarı niteliği taşır. Fidyeler kişinin durumuna göre farklıydı; siyer kaynaklarına göre okuma yazma bilen ama fidye ödeyemeyen esirler, Medineli çocuklara okuma yazma öğretmeleri karşılığında serbest bırakıldı. Peygamberimiz esirlere iyi davranılmasını tavsiye etti; esirlerden biri, Müslümanların kendilerine ekmek yedirip kendilerinin hurma ile yetindiğini sonradan anlatmıştır.",
         "Bedir'in bir başka önemli sonucu, Müslümanların Arap yarımadasındaki konumunu yükseltmesiydi. Kureyş'in liderlerinden birçoğunun ölmesi Mekke'de büyük bir sarsıntı yarattı; Medine'deki Müslüman topluluğun artık hesaba katılması gereken bir güç olduğu anlaşıldı. Bununla birlikte Peygamberimiz zaferi bir kibir vesilesi yapmadı; yeni Müslümanlara karşı yumuşak, yurttaşlara karşı adil kalmaya devam etti.",
         "Bedir'de şehit düşen on dört sahabî, İslâm tarihinde ilk şehitler arasında yer alır; Peygamberimiz onların ardından dua etti. Bedir'in hatırası, Müslümanlar için her zaman umut ve tevekkül örneği olarak anılmıştır.",
         "Bedir'e katılanlara “Bedir ehli” denir. Hâtıb b. Ebî Beltaa hadisinde Peygamberimiz, Allah'ın Bedir ehline bakıp “Dilediğinizi yapın, sizi bağışladım” buyurduğunu bildirmiştir (Buhârî). Bedir Savaşı, sayıca az olan bir topluluğun, ihlâs, tevekkül ve dua ile Allah'ın yardımıyla büyük bir zafere ulaştığını gösteren, Kur'an'da “Furkan günü” (hak ile bâtılın ayrıldığı gün) diye anılan önemli bir olaydır.",
     ],
     "dersler": ["Sayıdan çok iman, ihlâs ve tevekkül önemlidir.", "Esire bile adaletle ve merhametle davranmak İslâm ahlâkındandır.", "Dua ile birlikte çalışmak ve istişare etmek gerekir.", "Faydalı öneri, kimden gelirse gelsin kabul edilmelidir.", "Allah'ın yardımı, sabır ve samimiyetle gelir."]},
    {"id": "uhud", "tur": "dini", "emoji": "🏔️", "ad": "Uhud Savaşı", "kaynak": "Âl-i İmrân, 121-175; siyer",
     "ozet": [
         "Bedir'deki yenilginin acısını çıkarmak isteyen Mekkeliler, hicretin üçüncü yılı Şevval ayında yaklaşık üç bin kişilik bir orduyla Medine'ye yöneldi. Ordunun başında Ebû Süfyân vardı; yanlarında iki yüz süvari, yedi yüz zırhlı asker ve kadınlar bulunuyordu. Peygamberimiz (s.a.v.) ashabıyla istişare etti. Kendisi şehir içinde savunma yapmayı uygun görmüştü; ancak Bedir'e katılamayan ve savaşmak isteyen gençlerin çoğunluğunun görüşü üzerine şehir dışına, Uhud Dağı'nın eteğine çıkıldı.",
         "Yolda münafıkların başı Abdullah b. Übey, Müslüman ordusunun yaklaşık üçte biri olan üç yüz kişiyle geri döndü. Böylece Müslümanlar yaklaşık yedi yüz kişiyle Uhud Dağı'nın eteğinde karşılık verdi. Peygamberimiz, Uhud'u arkasına alıp, ordusunu dizdi. Arkadan dolanılmaması için Aynayn Tepesi'ne elli okçuyu yerleştirdi ve onlara, “Biz kazansak da kaybetsek de sizi çağırmadıkça yerinizden ayrılmayın” diye tembihledi (Buhârî).",
         "Savaşın başında Müslümanlar üstünlük sağladı, müşrikler dağıldı. Bunu gören okçuların çoğu “zafer kazanıldı, ganimet toplayalım” diyerek tepeden indi. Komutanları Abdullah b. Cübeyr ve birkaç arkadaşı emri hatırlatıp yerlerinde kalsa da, Hâlid b. Velîd'in süvarileri boşalan tepeden Müslümanların arkasına dolandı. Müslümanlar kuşatma altında kaldı; birdenbire zafer, sarsıcı bir sıkıntıya dönüştü. Abdullah b. Cübeyr ve yanındakiler sonuna kadar direnerek şehit düştü.",
         "Bu baskın sonucunda yetmiş kadar Müslüman şehit oldu. Bunların arasında Peygamberimiz'in amcası Hz. Hamza ve sancaktar Mus'ab b. Umeyr de vardı. Hz. Hamza, Vahşî b. Harb tarafından şehit edildi; Mus'ab'ın şehadetinden sonra sancağı Hz. Ali aldı. Peygamberimiz yüzünden yaralandı, dişi kırıldı, miğferinin halkaları yanağına batmıştı. Bir ara “Muhammed öldürüldü” diye haber yayıldı ve bazı Müslümanlar moralini yitirdi; kimi sahabîler silahlarını bırakmak üzere oturdu. Ancak Ka'b b. Mâlik onun hayatta olduğunu fark edip, “Müjde ey Müslümanlar! Resûlullah burada!” diye seslendi.",
         "Peygamberimiz'i koruyan sahabîler, özellikle Talha b. Ubeydullah, Ebû Dücâne ve Sa'd b. Ebî Vakkâs, büyük fedakârlık gösterdi. Ebû Dücâne Peygamberimiz'e arkasını dönüp onu oklardan korudu. Peygamberimiz Sa'd'a, “At Sa'd, anam babam sana feda olsun” buyurdu (Buhârî). Hz. Ebû Bekir, Hz. Ömer, Hz. Ali ve diğerleri de onun yanında yer aldı. Medineli hanım Ümmü Umâre (Nesîbe) de Peygamberimiz'i savunanlar arasındaydı.",
         "Ebû Süfyân dağın altından seslenip “Aranızda Muhammed var mı? Ebû Bekir var mı? Ömer var mı?” diye sordu. Peygamberimiz cevap vermemelerini istedi. Ardından Ebû Süfyân putlarını öven sözler söyleyince, Peygamberimiz'in isteğiyle Hz. Ömer, “Allah daha yücedir, daha büyüktür” karşılığını verdi (Buhârî). Müşrikler sonunda Mekke'ye döndü. Müslümanlar yaralıları topladı, şehitleri defnetti. Peygamberimiz, “Uhud bizi seven ve bizim sevdiğimiz bir dağdır” buyurmuştur (Buhârî).",
         "Âl-i İmrân sûresi bu olaya uzun uzun değinir. Mealen, “Gevşemeyin, üzülmeyin; eğer mü'minseniz üstün olan sizsiniz” (Âl-i İmrân, 139). Bu âyetler, yenilgi sırasında teselli ve öğüt verir; “Muhammed ancak bir elçidir, ondan önce de elçiler gelip geçti” diyerek Peygamberimiz'in vefatı hâlinde de dinin sürmesi gerektiğini bildirir (Âl-i İmrân, 144). Allah ayrıca, savaş meydanını terk edenleri bağışladığını da haber verir (Âl-i İmrân, 155).",
         "Uhud'dan sonra sahabîlerin tutumu da öğreticidir. Şehit düşen yakınlarının yası içinde olmalarına rağmen, Medine'ye dönmeyip ertesi gün düşmanı takibe çıktılar. Kur'an bunları, “Yaralandıktan sonra bile Allah'a ve Resûlü'ne icabet edenler” diye över (Âl-i İmrân, 172). Böylece Uhud, bir yenilginin ruhsal olarak toparlanabileceğini gösteren bir olay olarak da hafızalarda kaldı.",
         "Peygamberimiz'e, bu kadar zorluğa rağmen, “Onlara karşı yumuşak davrandın; eğer kaba ve katı yürekli olsaydın etrafından dağılırlardı” buyrulur; yani yenilgiden sonra bile affetmek ve istişareye devam etmek öğütlenir (Âl-i İmrân, 159). Ertesi gün Peygamberimiz yaralı sahabîlerle düşmanı Hamrâülesed'e kadar takip etti; Allah bu davranışı da Kur'an'da övdü (Âl-i İmrân, 172-174). Uhud, kaybedilen bir savaşın bile, ibret ve olgunlaşma için bir ders olabileceğini gösterir.",
     ],
     "dersler": ["Komutanın emri titizlikle uygulanmalı.", "Yenilgiden ibret alınır, ümit kesilmez.", "Dünyaya tamah etmek, başarıyı kaybettirebilir.", "Zor anda Allah'a güvenmek ve birlikte kalmak gerekir.", "Hata yapanları affetmek ve istişareyi sürdürmek, liderliğin gereğidir."]},
    {"id": "hendek", "tur": "dini", "emoji": "🛡️", "ad": "Hendek Savaşı", "kaynak": "Ahzâb, 9-25; siyer",
     "ozet": [
         "Hicretin beşinci yılında Bedir ve Uhud'dan sonra Medine'ye karşı üçüncü büyük saldırı geldi. Medine'den çıkarılan Nadîroğulları'nın önderleri Mekke'ye gidip Kureyş'i savaşa teşvik etti, sonra Gatafân ve başka kabileleri de kendi yanlarına çektiler. Kaynaklarda “Ahzâb”, yani birleşik gruplar denilen bu ordunun sayısı on bin civarında anılır. Medine'yi savunan Müslümanların sayısı ise yaklaşık üç bindi.",
         "Peygamberimiz (s.a.v.) bu büyük tehdit karşısında sahabîlerle istişare etti. Selmân-ı Fârisî, doğduğu ülkede düşman gelince şehrin etrafına hendek kazıldığını anlattı ve bu plan uygun bulundu. Medine'nin üç tarafı evler, hurmalıklar ve kayalıklarla kısmen korunuyordu; açık olan kuzey kesime hendek kazılması kararlaştırıldı. Hendek, Araplar arasında o zamana kadar pek bilinmeyen bir savunma yöntemiydi. Çalışma, bölgeler paylaştırılarak yürütüldü.",
         "Hendek kazma işi, kış soğuğunda ve kıtlık günlerinde yapıldı. Sahabîler yiyeceğin azlığından karınlarına taş bağlıyorlardı; Peygamberimiz de karnına iki taş bağlamıştı. Peygamberimiz onlarla birlikte toprak taşıdı ve çalışırken, sahabîlerle birlikte “Biz Muhammed'e biat edenleriz, hayatta kaldığımız sürece cihad üzere” anlamında şiirler okundu (Buhârî). Câbir b. Abdullah, Peygamberimiz'in açlığını görünce evine koşup az bir yiyecekle hazırladığı yemeği Peygamberimiz'e sundu; Peygamberimiz o yemeği besmele ile bereketlendirdi ve yüzlerce kişi doyuncaya kadar yediler (Buhârî).",
         "Rivayete göre hendek kazılırken sert bir kayaya rastlandı. Peygamberimiz kazmayı vurunca kayadan kıvılcımlar çıktı ve kaya parçalandı; bu sırada Müslümanlara ileride fethedilecek yerlerle ilgili müjdeler verdiği anlatılır. Bu rivayet sahabîlerin umudunu artıran bir olay olarak aktarılır.",
         "Düşman ordusu gelince hendeği görüp şaşırdı; bunu bir Arap hilesi olarak değerlendirdiler. Karşıya geçemeyince kuşatmayı sürdürdüler. Zaman zaman ok atışmaları oldu. Bir gün Amr b. Abdüved gibi bazı süvariler, hendeğin dar bir yerinden atlayarak geçtiler; Hz. Ali, Amr'la teke tek çarpışarak onu etkisiz hâle getirdi. Kuşatma uzadıkça Müslümanların sıkıntısı arttı; bir ara savaşın şiddetinden namaz vakitleri bile geçirildi (Buhârî).",
         "Bu sırada Medine'deki Yahudi kabilesi Kurayzaoğulları'nın antlaşmayı bozduğu haberi geldi. Bu durum, Müslümanları hem önden hem arkadan tehdit altına soktu. Ahzâb sûresi bu sıkıntıyı çok çarpıcı anlatır: Mealen, gözler kaymış, yürekler gırtlağa gelmişti; mü'minler çetin bir imtihana tabi tutuldu ve şiddetle sarsıldı. Münafıklar ise “Allah ve Resûlü bize aldatıcı vaatte bulundu” diyordu. Buna karşılık gerçek mü'minler, “İşte bu, Allah'ın ve Resûlü'nün bize vaat ettiğidir; Allah ve Resûlü doğru söylemiştir” diyerek imanlarını artırdılar.",
         "Nu'aym b. Mes'ûd adlı bir kişi gizlice Müslüman olduktan sonra düşman safları arasında güvensizlik doğurdu; bu da müttefiklerin birbirine olan güvenini sarstı. Peygamberimiz ise yardım için dua ediyordu: “Ey Kitab'ı indiren, hesabı çabuk gören Allah'ım! Bu toplulukları bozguna uğrat.” (Buhârî) Sonunda gece soğuk ve şiddetli bir rüzgâr çıktı; çadırlar söküldü, ateşler söndü, kazanlar devrildi. Ahzâb sûresine göre Allah, mealen, onlara bir rüzgâr ve sizin görmediğiniz ordular (melekler) gönderdi ve mü'minleri savaştan kurtardı. Düşman ordusu dağılıp geri çekildi.",
         "Hendek Savaşı'nın sonucu, Müslümanlar için büyük bir dönüm noktası oldu. Uhud'dan sonra Medine'nin üzerine gelen en büyük tehditti ve Müslümanlar neredeyse hiç kayıp vermeden bundan kurtuldu. Bu savaşta Müslümanlardan birkaç şehit verildi; Sa'd b. Muâz ağır yaralanmıştı ve daha sonra bu yarasından vefat etti. Düşman ise büyük bir moral çöküşü yaşadı.",
         "Savaştan sonra Peygamberimiz Kurayzaoğulları'nın antlaşmayı bozması meselesine yöneldi ve onların bulunduğu yeri kuşattı. Bu olay, hendek mücadelesinin devamı olarak siyer kaynaklarında yer alır. Hendek, savaş boyunca sahabîlerin sabrını, dayanışmasını ve tevekkülünü ortaya koyan bir sınav olmuş; Ahzâb sûresinin ilk âyetleri de bu olayları ele almıştır.",
         "Peygamberimiz bu olaydan sonra, “Bundan sonra biz onlarla savaşırız, onlar bize savaş açamazlar” buyurdu (Buhârî). Gerçekten de Kureyş bundan sonra Medine'ye bir daha büyük bir saldırı düzenleyemedi. Hendek Savaşı, Müslümanların hem akılcı plan, hem tevekkül, hem de sabırla nasıl en büyük tehlikeyi atlattığını gösteren bir olaydır.",
     ],
     "dersler": ["Akılcı plan yapmak ve istişare etmek önemlidir.", "Zorlukta sabır ve dua, mü'minin en büyük sığınağıdır.", "Faydalı fikir kimden gelirse gelsin kabul edilmelidir.", "Lider, zahmeti ve açlığı halkıyla birlikte paylaşır.", "Büyük sıkıntı, imanı sağlam olanları daha da güçlendirir."]},
    {"id": "hudeybiye", "tur": "dini", "emoji": "🖋️", "ad": "Hudeybiye Antlaşması", "kaynak": "Fetih, 1-29; Buhârî",
     "ozet": [
         "Hicretin altıncı yılında Peygamberimiz (s.a.v.) rüyasında Müslümanların Mescid-i Harâm'a güvenle, saçlarını tıraş etmiş ya da kısaltmış olarak girdiğini gördü. Bu rüya, Fetih sûresinde de mealen şöyle haber verilir: “Allah, Resûlü'nün rüyasını gerçekten doğru çıkardı: Allah dilerse güven içinde, başlarınızı tıraş etmiş ya da kısaltmış olarak, korkmadan Mescid-i Harâm'a gireceksiniz” (Fetih, 27). Bunun üzerine Peygamberimiz, yaklaşık bin dört yüz sahabîyle umre için Mekke'ye yola çıktı. Savaş niyetleri yoktu; yanlarında kurbanlık develer vardı, kılıçlarını kınlarında taşıyorlardı ve ihrama girmişlerdi.",
         "Mekkeliler bu durumu duyunca Müslümanların şehre girmesine izin vermemeye karar verdi. Hâlid b. Velîd'in komutasındaki süvariler yola çıktı. Peygamberimiz, çatışmadan kaçınmak için yolunu değiştirdi. Yolda devesi Kasvâ, Mekke'ye yakın bir yerde çöktü. Sahabîler devenin inat ettiğini düşündü; Peygamberimiz ise, “Onu Fil'i durduran Allah durdurdu” buyurdu ve Kureyş'in Allah'ın haram kıldığı şeylere saygı göstermeyi isteyeceği her teklifi kabul edeceğini söyledi (Buhârî). Böylece Hudeybiye'de konakladılar.",
         "Müşriklerle elçiler gidip geldi. Kureyş'in elçilerinden Urve b. Mes'ûd, Müslümanları görüp döndüğünde, “Kisrâ'nın, Kayser'in, Necâşî'nin sarayına gittim; ama hiçbir hükümdarın ashabı kendisine Muhammed'in ashabının ona gösterdiği saygıyı göstermiyor” demiştir (Buhârî). Peygamberimiz, Mekke'ye elçi olarak önce Hz. Ömer'i göndermek istedi; Hz. Ömer, Mekke'de kendisini koruyacak kabilesinin bulunmadığını söyleyince Hz. Osman gönderildi. Osman'ın öldürüldüğü haberi yayılınca, sahabîler bir ağacın altında Peygamberimiz'e biat etti. Buna “Bey'at-ı Rıdvân” denir; Fetih sûresi, mealen “Mü'minler sana ağacın altında biat ederken Allah onlardan razı olmuştur” diyerek bu biattan razı olduğunu bildirir (Fetih, 18). Peygamberimiz kendi elini Osman'ın eli sayarak onun adına da biat etti.",
         "Sonunda Süheyl b. Amr ile antlaşma yapıldı. Maddeler Müslümanlara zor göründü: Müslümanlar o yıl geri dönecek, ertesi yıl umre için gelecekti; Mekke'den Medine'ye kaçan kişi geri verilecek, Medine'den Mekke'ye gidenler iade edilmeyecekti; on yıl savaş olmayacaktı; kabileler dilediği tarafın müttefiki olabilecekti. Antlaşma metninde “Bismillâhirrahmânirrahîm” yazılmasına, ardından “Muhammedün Resûlullâh” yazılmasına Süheyl itiraz etti. Peygamberimiz bunları da kabul etti, Hz. Ali'ye “Resûlullah” kelimesini kendi eliyle silmesini söyledi; Ali ise silmeye çekindi, bunun üzerine Peygamberimiz o kelimeyi kendi eliyle sildi (Buhârî).",
         "Sahabîler çok üzüldü; Hz. Ömer bile itiraz etti ve “Biz hak üzere değil miyiz? Neden dinimiz konusunda zillet gösterelim?” dedi. Peygamberimiz, “Ben Allah'ın kulu ve elçisiyim; O'na isyan etmem, O beni yardımsız bırakmaz” karşılığını verdi. Tam o sırada Mekke'den kaçıp Müslümanlara sığınan Ebû Cendel zincirlerle geldi; Süheyl, antlaşma gereği onu geri istedi. Müslümanların gözleri önünde Ebû Cendel'in geri verilmesi, sahabîler için en ağır an oldu. Peygamberimiz ona sabretmesini söyledi ve Allah'ın ona bir çıkış yolu göstereceğini müjdeledi.",
         "Antlaşma bittikten sonra Peygamberimiz, “Kalkın, kurbanlarınızı kesin, tıraş olun” buyurdu. Kimse kalkmadı; emri üç defa tekrarladı. Üzüntü içindeki sahabîler adeta donup kalmıştı. Hz. Ümmü Seleme'nin tavsiyesiyle Peygamberimiz hiçbir şey söylemeden kurbanını kesti ve tıraş oldu. Bunu görünce sahabîler de aynısını yaptı. Rivayete göre üzüntüden birbirlerini tıraş ederken az kalsın birbirlerinin başını kesecek kadar gerildiler (Buhârî).",
         "Dönüş yolunda Fetih sûresi indi: mealen, “Şüphesiz biz sana apaçık bir fetih verdik.” Hz. Ömer bunun bir fetih olup olmadığını sorunca Peygamberimiz, “Evet” diye cevap verdi. Antlaşma sayesinde savaş durdu; insanlar Müslümanlarla serbestçe görüştü ve İslâm'ı daha iyi tanıdı. İki yıl içinde Müslüman olanların sayısı önceki yıllardan fazla oldu. Hâlid b. Velîd ve Amr b. Âs gibi isimler bu süreçte Müslüman oldu. Mekke'den gelip Müslüman olan Ebû Basîr ve arkadaşlarının Kureyş'in ticaret yollarını rahatsız etmesi üzerine Kureyş, bu maddenin kaldırılmasını kendisi istedi.",
         "Hz. Ömer, sonradan o günkü itirazı için sadaka verdiğini, oruç tuttuğunu ve namaz kıldığını anlatır. Antlaşmanın bir maddesi gereği Hüzâa kabilesi Müslümanların, Bekir oğulları ise Kureyş'in müttefiki olmuştu. Bekir oğulları Hüzâa'ya saldırdığında Kureyş de buna destek verdi. Mekkelilerin antlaşmayı bozması ise hicretin sekizinci yılında Mekke'nin kan dökülmeden fethine yol açtı. Hudeybiye, görünüşteki geri adımın uzun vadede en büyük zafere dönüşebileceğini gösteren bir olaydır.",
     ],
     "dersler": ["Uzun vadeli hayır için kısa vadeli taviz verilebilir.", "Barış, dinin yayılmasına yardım eder.", "Peygamber'e teslimiyet, zorlu anlarda bile hayırlıdır.", "İstişare ve danışmak, doğru çözümü bulmaya yardım eder.", "Sabır ve güven, görünürdeki yenilgiyi apaçık bir fetihe çevirebilir."]},
    {"id": "fetih", "tur": "dini", "emoji": "🕊️", "ad": "Mekke'nin Fethi", "kaynak": "Nasr sûresi; Fetih; siyer",
     "ozet": [
         "Hicretin altıncı yılında Peygamberimiz (s.a.v.) ile Mekkeliler arasında Hudeybiye Antlaşması yapıldı. Bu antlaşmaya göre taraflar on yıl savaşmayacak, kabileler isteyen tarafın müttefiki olabilecekti. Hüzâa kabilesi Müslümanların, Bekir oğulları ise Kureyş'in müttefiki oldu. Yaklaşık iki yıl sonra Bekir oğulları Hüzâa'ya gece baskın yaptı; Kureyş de silah ve adam yardımıyla onlara destek verdi. Bu, antlaşmanın fiilen bozulması anlamına geliyordu.",
         "Hüzâalılar durumu Medine'ye bildirdi. Mekkeliler hata yaptıklarını anlayıp Ebû Süfyân'ı antlaşmayı yenilemek için Medine'ye gönderdi; ancak bu girişim sonuç vermedi. Peygamberimiz hazırlıkları gizli yürüttü. Hicretin sekizinci yılında Ramazan ayında yaklaşık on bin kişilik orduyla yola çıktı. Amaç, kan dökmeden Mekke'yi almaktı.",
         "Ordu Mekke yakınlarındaki Merrüzzahrân'da konakladı. Peygamberimiz her askerin ayrı ateş yakmasını emretti; geceleyin binlerce ateşin yandığını gören Mekkeliler şaşkına döndü. Peygamberimiz'in amcası Abbâs, Ebû Süfyân'ı yanına alıp Peygamberimiz'in huzuruna götürdü. Ebû Süfyân orada Müslüman oldu. Peygamberimiz ona, “Kim Ebû Süfyân'ın evine girerse güvendedir; kim kapısını kapatırsa güvendedir; kim Mescid-i Harâm'a girerse güvendedir” buyurdu.",
         "Ordu dört koldan Mekke'ye girdi. Peygamberimiz askerlere, kendilerine karşı koyanlar dışında savaşmamalarını emretmişti. Bir iki noktada küçük bir direniş oldu; Hâlid b. Velîd'in girdiği kolda birkaç müşrik ölürken Müslümanlardan da birkaç kişi şehit oldu. Fakat şehir genel olarak kansız biçimde teslim oldu.",
         "Peygamberimiz devesinin üzerinde, başını öne eğmiş hâlde, tevazu içinde şehre girdi. Rivayete göre Fetih sûresini okuyordu ve başı öyle eğikti ki sakalı devenin semerine değecek gibiydi. Yıllarca eziyet gördüğü, yurdundan çıkarıldığı yere şimdi zafer ve alçakgönüllülükle dönüyordu. Sonra Kâbe'yi tavaf etti. O sırada Kâbe'nin çevresinde üç yüz altmış kadar put vardı. Peygamberimiz elindeki asayla bunlara işaret ederek, mealen “Hak geldi, bâtıl yok oldu; bâtıl zaten yok olmaya mahkûmdur” (İsrâ, 81) âyetini okudu ve putlar yıkıldı. Kâbe'nin içindeki resimler de sildirildi.",
         "Mekkeliler Kâbe'nin etrafında toplanıp ne olacağını bekliyordu. Peygamberimiz onlara, “Ne yapacağımı sanıyorsunuz?” diye sordu; onlar da “Hayır; sen kerem sahibi bir kardeşsin, kerem sahibi bir kardeşin oğlusun” dediler. Peygamberimiz, Hz. Yûsuf'un kardeşlerine söylediği sözü hatırlatarak, mealen “Bugün size kınama yoktur” (Yûsuf, 92) ve “Gidin, hepiniz serbestsiniz” anlamında bir genel af ilan etti. Yalnızca birkaç kişi (ağır suçlular) istisna tutuldu; onların da bir kısmı sonra pişman olup affedildi.",
         "Bu hoşgörü karşısında Mekkelilerin çoğu İslâm'ı kabul etti. Hz. Bilâl, bir zamanlar Mekke'de işkence gören köle iken, Kâbe'nin damına çıkıp ezan okudu. Kâbe'nin anahtarları ise rivayete göre Osman b. Talha'ya iade edildi. Böylece Mekke'de adalet ve af birlikte uygulanmış oldu.",
         "Mekke'nin fethi yalnız askerî bir başarı değil, aynı zamanda ahlâkî bir zaferdi. Fetihten önce Peygamberimiz, Mekke'de ona ve ashabına büyük acılar yaşatmış kimselerin kendisinden intikam almasını beklediklerini biliyordu. Buna rağmen genel af ilan etmesi, İslâm'ın intikam üzerine değil, hidayet ve rahmet üzerine kurulduğunu gösterdi. Hatta Kureyş'in ileri gelenlerinden Safvân b. Ümeyye ve İkrime b. Ebû Cehil gibi kişiler önce kaçmış, sonra Peygamberimiz tarafından affedilmiş ve Müslüman olmuşlardır.",
         "Fethin ertesi günlerinde Peygamberimiz Mekke'de bir süre kaldı, insanlara İslâm'ı öğretti, bazı putların bulunduğu yerleri temizletti. Mekke'nin kutsiyeti hatırlatılarak orada kan dökülmemesi, ağaçların kesilmemesi ve avların ürkütülmemesi gerektiği bildirildi (Buhârî, Müslim). Peygamberimiz, Mekke halkından hiçbirini zorla Müslüman etmedi; insanlar kendi istekleriyle gelip biat etti.",
         "Nasr sûresi bu zaferin ardından, mealen “Allah'ın yardımı ve fetih geldiğinde, insanların akın akın Allah'ın dinine girdiğini gördüğünde, Rabbini hamd ile tesbih et ve O'ndan bağışlanma dile; çünkü O tövbeleri çok kabul edendir” der. Hz. Âişe'nin rivayetine göre Peygamberimiz bu sûre inince namazlarında rükû ve secdede çokça “Sübhâneke Allâhümme Rabbenâ ve bihamdike, Allâhümmağfir lî” derdi (Buhârî). İbn Abbâs'tan, sûrenin Peygamberimiz'in ecelinin yaklaştığına işaret olarak anlaşıldığı da rivayet edilir. Zaferin ardından kibir değil, şükür ve istiğfar öğretilmiştir.",
     ],
     "dersler": ["Güç varken affetmek en büyük erdemdir.", "Zafer kibir değil, şükür ve tevazu getirir.", "Verilen sözü tutmak ve ahde vefa, toplumların barışının temelidir.", "Af, kalpleri kazanmanın en güçlü yoludur.", "Bir davaya sabır ve istikrarla bağlı kalmak sonunda sonuç verir."]},
    {"id": "kab", "tur": "dini", "emoji": "🌙", "ad": "Kâ'b b. Mâlik'in Tövbesi", "kaynak": "Tevbe, 117-119; Buhârî",
     "ozet": [
         "Kâ'b b. Mâlik, Medineli Ensâr'dan, Hazrec kabilesinin Selime koluna mensup, güzel şiirleriyle de tanınan bir sahabîydi. İkinci Akabe Biatı'nda bulunmuş, Uhud'a ve sonraki seferlerin çoğuna katılmıştı. Bedir'de bulunmamıştı; çünkü Bedir'e çıkış, bir savaştan çok kervanı takip etmek niyetiyle başlamış ve bu yüzden kimse geri kalanı kınanmamıştı. Hicretin dokuzuncu yılında Peygamberimiz (s.a.v.), Tebük seferine çıkma çağrısı yaptı. Sefer çok zor bir zamandaydı: yaz sıcağı, hurma hasat mevsimi, uzun mesafe ve güçlü bir Bizans ordusuyla karşılaşma ihtimali vardı.",
         "Kâ'b'ın kendi anlatımına göre (Buhârî) o güne kadar hiçbir savaştan geri kalmamıştı; bu sefer ise hiç olmadığı kadar rahat ve zengindi, iki bineği vardı. Her sabah hazırlanmaya karar veriyor, fakat işleri yarına bırakıyordu. Ordu yola çıktı ve o hâlâ “Nasıl olsa yetişirim” diyordu. Sonunda ordu çok uzaklaşmıştı. Medine'de geriye bakınca kendisi gibi mazeretsiz kalanların ya münafık ya da gerçekten mazur olan zayıf kimseler olduğunu görünce derin bir pişmanlık duydu.",
         "Peygamberimiz Tebük'te iken “Kâ'b ne yaptı?” diye sordu. Beni Selime'den biri “Ya Resûlallah, onu giysileri ve gösterişi alıkoydu” deyince Muâz b. Cebel, “Ne kötü söyledin; vallahi biz onda hayırdan başka bir şey bilmiyoruz” dedi; Peygamberimiz sustu. Sefer sonunda herhangi bir çarpışma olmadan dönüldü. Peygamberimiz Medine'ye döndüğünde önce mescide gidip iki rekât namaz kıldı.",
         "Geri kalanlar, seksen kadar kişi, Peygamberimiz'e gelip yeminle mazeretler sundu. Peygamberimiz onların dış hâllerini kabul etti, onlara biat verdi, bağışlanma diledi ve kalplerini Allah'a bıraktı. Kâ'b ise yalan söylemeyi düşündü, fakat sonunda gerçeği söylemeye karar verdi. Peygamberimiz'in yüzüne bakıp, “Vallahi, mazeretim yoktu; hiç bu kadar güçlü ve zengin olmamıştım” dedi. Peygamberimiz, “Bu doğru söyledi; kalk, Allah senin hakkında hüküm verene kadar bekle” buyurdu.",
         "Kâ'b'la birlikte Mürâre b. Rebî' ve Hilâl b. Ümeyye de mazeret öne sürmeden doğruyu söylemişti. Peygamberimiz Müslümanların bu üç kişiyle konuşmamasını emretti. Elli gün boyunca kimse onlarla konuşmadı; selâmlarını bile almadılar. Kâ'b, amcaoğlu Ebû Katâde'nin bahçe duvarından atlayıp yanına girdiğini, selâm verdiğini ama cevap alamadığını anlatır. Yeryüzü bütün genişliğiyle ona dar gelmeye başlamıştı. Kırk gün sonra Peygamberimiz hanımlarından da uzak durmalarını bildirdi.",
         "Bu sıkıntılı günlerde Gassân kralından bir mektup geldi: “Duyduğumuza göre arkadaşın sana kötü davranmış; yanımıza gel, seni onurlandırırız.” Kâ'b bunu da başka bir imtihan olarak gördü ve mektubu yaktı. Dünya zenginliği ve nazlı bir yaşam bile onu imanından ve Peygamberimiz'e bağlılığından alıkoyamadı.",
         "Elli gün dolduğunda sabah namazından sonra evinin damında otururken, Sel' dağından yükselen bir ses duydu: “Müjde sana ey Kâ'b b. Mâlik!” Kâ'b secdeye kapandı. Allah, Tevbe sûresinde, mealen, geri bırakılan üç kişinin tövbesini kabul ettiğini bildirmişti: “Yeryüzü bütün genişliğine rağmen onlara dar gelmişti, kendi canları da kendilerine dar gelmişti; Allah'tan yine yalnız Allah'a sığınmaktan başka çare olmadığını anlamışlardı. Sonra onlar tövbe etsinler diye Allah onlara yönelmişti” (Tevbe, 118). Müjdeyi veren sevinçle koşan insanlardan biri Talha b. Ubeydullah'tı; Kâ'b'ı mescitte karşılayıp tebrik etti.",
         "Peygamberimiz yüzü ışıldayarak ona, “Annenin seni doğurduğu günden beri geçen en hayırlı gününle müjdelen” buyurdu. Kâ'b, tövbesinin kabul edilmesinin şükrü olarak malını Allah yoluna adamak istedi; Peygamberimiz ise bir kısmını kendisine bırakmasını tavsiye etti. Kâ'b, “Allah beni doğruluğumla kurtardı; hayatım boyunca yalnız doğruyu söyleyeceğim” diye söz verdi. Tevbe sûresi, mealen, “Ey iman edenler! Allah'tan korkun ve doğru olanlarla beraber olun” (Tevbe, 119) buyurarak bu hikâyeyi bir ilkeye bağlar.",
         "Tebük seferinden geri kalanlar arasında hakiki mazereti olanlar da vardı: yaşlılar, hastalar ve binek bulamayan fakirler. Tevbe sûresi bu kimselerin sorumlu olmadığını bildirir. Kâ'b ve arkadaşları ise bu gruba girmiyordu; bu yüzden imtihanları daha ağırdı. Fakat doğruyu söylemeleri, onları münafıkların tavrından ayırdı.",
         "Bu olay, bir toplumda vazifeyi ihmal eden kişiye karşı gösterilen disiplin ile merhameti birlikte öğretir. Elli günlük sosyal dışlanma, bir ceza değil, bir terbiye ve tövbe sürecini ifade ediyordu; sonunda affedilince ise tüm Müslümanlar sevinç duydu.",
         "Bu hikâyede mazeret uydurarak kurtulduğunu sananlar, aslında Allah'a hesap vermeye ertelenmişti. Doğruyu söyleyen üç sahabî ise ağır bir sınav verdi, fakat sonunda tövbeleri kabul edildi. Kâ'b, ömrünün sonuna kadar doğruluğunu korudu.",
     ],
     "dersler": ["Doğruluk kurtarır; yalan geçici bir rahatlık, gerçek bir yük verir.", "Tövbe kabul edilir; sabır ve samimiyet sonuç verir.", "Hata yapıldığında bahane aramak yerine hatayı kabul etmek gerekir.", "Ertelemek, insanı farkında olmadan büyük fırsatlardan mahrum eder.", "İmtihan anında Allah'a bağlılık ve sabır gerekir."]},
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
         "Hicretin onuncu yılında Peygamberimiz (s.a.v.) hac için Mekke'ye gitti. Hayatında yaptığı tek hac olduğu ve ardından kısa süre sonra vefat ettiği için bu hacca “Veda Haccı” denir. Peygamberimiz Zilkade ayının sonlarında Medine'den yola çıktı; kendisiyle birlikte çok büyük bir Müslüman kalabalığı hacca katıldı. Rivayetlerde bu sayı yüz bin ve daha fazla olarak geçer. Peygamberimiz, “Hac ibadetlerinizi benden öğrenin; belki bu haccımdan sonra sizinle bir daha buluşamam” buyurmuştu (Müslim).",
         "Dokuz Zilhicce Cuma günü Arafat'ta Urene vadisinde, devesi Kasvâ'nın üzerinde Veda Hutbesi'ni okudu. Kalabalığın hepsi sesi duyamadığı için Rabîa b. Umeyye b. Halef gibi sahabîler cümleleri yüksek sesle tekrar ediyordu. Hutbenin metni tek bir rivayette değil, Câbir hadisi (Müslim) başta olmak üzere birçok rivayette parça parça nakledilir. Bu yüzden hutbe, Müslim'deki uzun hac hadisi ile diğer sahih rivayetlerin birleşmesinden oluşur.",
         "Peygamberimiz önce can ve mal dokunulmazlığını bildirdi: “Bu gününüz, bu ayınız, bu şehriniz nasıl haramsa, kanlarınız ve mallarınız da birbirinize öyle haramdır.” Böylece İslâm'ın can, mal ve namus emniyetine verdiği önemi, hac gibi büyük bir toplulukta ilan etmiş oldu. Hutbede ayrıca Cahiliye dönemi âdetlerinin ayaklar altına alındığı bildirildi.",
         "Sonra Cahiliye döneminin kan davalarının kaldırıldığını bildirdi ve ilk olarak kendi akrabalarından birinin, Rabîa b. el-Hâris'in oğlunun kanını bağışladığını söyledi. Faizin de ortadan kaldırıldığını açıkladı ve işe kendi amcası Abbâs'ın faiz alacağını silmekle başladı. Böylece önce kendi yakınlarından başlayarak adaleti uyguladı. Kadınlar hakkında, “Kadınlar konusunda Allah'tan korkun; siz onları Allah'ın emaneti olarak aldınız” buyurarak onlara iyi davranmayı ve haklarını gözetmeyi emretti.",
         "Hutbenin en önemli kısımlarından biri insanların eşitliğidir. Ahmed b. Hanbel'in rivayet ettiği metinde şöyle geçer: “Ey insanlar! Rabbiniz birdir, babanız birdir. Hepiniz Âdem'densiniz, Âdem de topraktandır. Arabın Arap olmayana, Arap olmayanın Arap'a, kırmızının siyaha, siyahın kırmızıya takvâ dışında bir üstünlüğü yoktur.” Bu söz, ırk, renk ve soy ayrımının İslâm'da değer ölçüsü olmadığını net biçimde bildirir. Peygamberimiz ayrıca insanlara, yedirdiklerinden köleleri de yedirmelerini ve onlara güzel davranmalarını tavsiye etti.",
         "Peygamberimiz ümmetine, Allah'ın Kitabı'na sarıldıkları sürece sapmayacaklarını bildirdi (Müslim). Başka rivayetlerde Kitap'la birlikte Sünnet'e ve Ehl-i Beyt'e de atıf vardır. Hutbenin sonunda, “Siz benden sorulacaksınız; ne diyeceksiniz?” diye sordu. Sahabîler, “Tebliğ ettiğine, görevini yerine getirdiğine, öğüt verdiğine şahitlik ederiz” dediler. Peygamberimiz işaret parmağını göğe doğru kaldırıp insanlara çevirerek, “Allah'ım, şahit ol!” dedi ve bunu üç kez tekrar etti. Ardından, “Burada bulunanlar bulunmayanlara ulaştırsın” buyurdu.",
         "Aynı günlerde Mâide sûresinin üçüncü âyeti, mealen “Bugün sizin için dininizi tamamladım, üzerinizdeki nimetimi bitirdim ve size din olarak İslâm'ı seçtim” indi. Hz. Ömer'in anlatımına göre bu âyet Arafat'ta, Cuma günü inmiştir (Buhârî, Müslim). Rivayete göre Nasr sûresi de bu dönemde, Mina'da nâzil oldu ve Peygamberimiz'in görevinin tamamlanmaya yaklaştığına işaret olarak anlaşıldı.",
         "Veda Hutbesi'nin yapıldığı Arafat meydanı, Müslümanlar için bugün de hac ibadetinin en önemli rüknünün yerine getirildiği yerdir. “Hac Arafat'tır” hadisi bu önemi vurgular. Peygamberimiz o gün öğleden sonra hutbeden sonra öğle ve ikindi namazlarını birleştirerek kıldırdı, ardından vakfeye durdu; gün batana kadar dua etti.",
         "Hutbede dile getirilen ilkeler, Peygamberimiz'in bütün hayatı boyunca verdiği mesajların bir özeti gibidir: Tevhid, adalet, eşitlik, kul hakkı ve emanet. Hutbenin sonunda “Hepiniz bana şahit olun” anlamındaki sözleri, mesajın sorumluluğunu da kalabalığa devreder; yani her Müslüman bu mesajı başkalarına ulaştırmakla yükümlüdür.",
         "Peygamberimiz bu hacdan birkaç ay sonra, hicretin on birinci yılı Rebîülevvel ayında vefat etti. Veda Hutbesi bu sebeple, onun ümmetine bıraktığı son büyük nasihat sayılır. Bugün de insan hakları, adalet, kardeşlik ve emanet konularında İslâm'ın temel ilkelerini özetleyen bir metin olarak okunur.",
     ],
     "dersler": ["İnsanlar eşittir; üstünlük ancak takvâdadır.", "Can, mal ve ırz dokunulmazdır.", "Kadınlara iyi davranmak, emanete sahip çıkmaktır.", "Kur'an ve Sünnet'e sarılan yolunu şaşırmaz.", "Hak bilgi, bilenden bilmeyene ulaştırılmalıdır."]},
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
    {"id": "ismail", "tur": "sure", "emoji": "🐑", "ad": "Hz. İsmâil ve Kurban Olayı", "kaynak": "Sâffât, 99-113; Hac, 34-37; Bakara, 127",
     "ozet": [
         "Hz. İbrâhim'in hayatı, Allah'ın kendisini defalarca imtihan ettiği bir hayattır. Kavminin onu ateşe atmasının ardından Allah onu kurtarmış, İbrâhim de Allah'ın emriyle memleketini bırakıp hicret etmişti. Bu yolculuk sırasında Rabbine şöyle yalvardı: “Rabbim, bana salihlerden olacak bir evlât ver.” (Sâffât, 100) Yaşlanmış olmasına rağmen bu dua kabul edildi.",
         "Allah, Sâffât sûresinin 101. ayetinde ona yumuşak huylu, halîm bir oğul müjdelediğini bildirir. Müslümanların çoğunluğu bu çocuğun Hz. İsmâil olduğunu kabul eder. Ayette isim geçmediği için bazı âlimler bunun Hz. İshak olduğunu da söylemiştir. Bu yüzden anlatılırken “rivayete göre” ve “âlimlerin çoğuna göre” ifadeleri kullanılır. Biz burada çoğunluğun görüşünü esas alıyoruz.",
         "Uzun süre çocuk hasreti çeken İbrâhim, bu müjdeden sonra büyük bir sevinç yaşadı. Hâcer ve küçük İsmâil'in Allah'ın emriyle Mekke'ye yerleştirilmesi, Zemzem'in çıkması ve Mekke'de yerleşimin başlaması bu aile için ayrı bir imtihan ve ayrı bir ikram olmuştu. İbrâhim, zaman zaman gelip oğlunu görürdü. İsmâil büyüdü ve babasıyla birlikte çalışıp koşuşturabilecek, ona omuz verecek çağa geldi.",
         "İşte tam bu sırada bir rüya geldi. Kur'an bu anı şöyle anlatır: “Çocuk, babasıyla birlikte koşuşturacak çağa erince İbrâhim dedi ki: Yavrucuğum, rüyamda seni kurban ettiğimi görüyorum. Bir düşün, ne dersin?” (Sâffât, 102) Peygamberlerin rüyaları vahiy hükmündedir. Dolayısıyla bu bir emirdi. Yine de İbrâhim, oğluna bunu sorarak hem ona saygı gösterdi hem de onun teslimiyetini gördü.",
         "İsmâil'in cevabı Kur'an'da şöyle geçer: “Babacığım, sana emredileni yap. İnşaallah beni sabredenlerden bulacaksın.” (Sâffât, 102) Bu cevapta üç ince nokta vardır. İsmâil, emri Allah'ın emri olarak gördü. Kendi gücüne değil, Allah'ın yardımına güvenerek “inşaallah” dedi. Kendisini sabredenlerden biri olarak görmek istedi. Genç yaşta bu olgunluk, onun peygamber olacağının da bir işaretiydi.",
         "Rivayetlere göre bu sırada şeytan, İbrâhim'i, Hâcer'i ve İsmâil'i bu emirden vazgeçirmek için üç ayrı yerde yanlarına geldi. Her seferinde onu taşla kovdular. Hac sırasında yapılan şeytan taşlama ibadetinin bu olaya bağlandığı rivayet edilir. Bu ayrıntı Kur'an'da değil, hadis ve tefsir kaynaklarında yer alır, bu yüzden ihtiyatla aktarılır.",
         "Kur'an, olayın en kritik anını şöyle anlatır: “Her ikisi de teslim olup İbrâhim oğlunu yüzüstü yatırınca, biz ona seslendik: Ey İbrâhim! Rüyayı gerçekleştirdin. Biz iyilik edenleri işte böyle ödüllendiririz. Şüphesiz bu, apaçık bir imtihandı.” (Sâffât, 103-106) Burada dikkat çeken şey, Allah'ın asıl maksadının kan akıtmak değil, kalpteki teslimiyeti ortaya çıkarmak olduğudur. İbrâhim oğlunu yatırmış, bıçağı uzatmış, her şeyi tam anlamıyla teslim etmişti. Gerisi Allah'ın lütfuydu.",
         "Allah, İsmâil'in yerine “büyük bir kurbanlık” verdi: “Biz ona büyük bir kurbanlık fidye verdik.” (Sâffât, 107) Hadis ve tefsir kaynaklarında bunun cennetten indirilen bir koç olduğu rivayet edilir. Bu ayrıntı da rivayet olduğu için kesin bilgi gibi sunulmaz. Allah ayrıca, İbrâhim'e selâm gönderdi, onu sonraki nesiller arasında güzel bir ün sahibi yaptı ve onun iyilik edenlerden olduğunu bildirdi (Sâffât, 108-111).",
         "Bu olay, İslâm'da kurban ibadetinin kaynağıdır. Peygamberimiz (s.a.v.) Medine'de kurban kesmiş ve kurbanı Müslümanlara sünnet olarak bırakmıştır. Kur'an bu ibadetin özünü şöyle belirtir: “Onların ne etleri ne de kanları Allah'a ulaşır; fakat Allah'a sizin takvânız ulaşır.” (Hac, 37) Yani kurban, bir hayvan kesmekten çok, Allah'a içten teslim olmak, paylaşmak ve yoksulu gözetmektir.",
         "Bu hâdise, baba ile oğul arasında örnek bir ilişkiyi de gösterir. İbrâhim oğluna danışmış, İsmâil de saygıyla ama kararlılıkla cevap vermiştir. Daha sonra bu ikili, Kâbe'yi birlikte yükselttiler ve “Rabbimiz, bizden kabul buyur, şüphesiz sen işitirsin, bilirsin” diye dua ettiler (Bakara, 127). Gerçek teslimiyet, hem Allah'ın emrine hem de hayırlı bir aile bağına dayanır.",
     ],
     "dersler": ["Allah'ın emrine teslimiyet imanın özüdür; gerçek imtihan sevdiklerimizle yapılır.", "İsmâil'in “inşaallah beni sabredenlerden bulacaksın” demesi: güç Allah'tan istenir, sabır O'nun yardımıyla olur.", "Allah, samimi teslimiyeti zorlaştırmadan kolaylaştırır ve karşılığını verir.", "Kurbanda asıl olan hayvan değil, takvâ ve paylaşmaktır.", "Baba oğul arasında istişare ve saygı örnek bir ailedir.", "Zor imtihanların ardından Allah'ın lütfu gelir."]},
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
         "Hz. Hamza, Abdülmuttalib'in oğlu ve Peygamberimiz (s.a.v.)'in amcasıdır. Yaşça ona çok yakındı; ayrıca Süveybe'den birlikte süt emdikleri için süt kardeşiydi. Kureyş'in cesur, güçlü ve cömert delikanlılarından biri olarak tanınırdı. Avcılığı çok severdi; Mekke'de sözü dinlenen, yiğitliğiyle bilinen biriydi. Peygamberlik başladıktan sonra bir süre Müslüman olmadı; fakat yeğenine karşı yapılan haksızlıkları da hoş görmezdi.",
         "Siyer kaynaklarında (İbn İshak, İbn Sa'd) anlatıldığına göre bir gün Safâ tepesinde Peygamberimiz otururken Ebû Cehil yanına geldi, ona hakaret etti ve eziyet etti. Peygamberimiz hiçbir karşılık vermeden sessizce evine döndü. Bu olayı, Abdullah b. Cud'ân'ın bir cariyesi evinin üstünden izledi.",
         "Hz. Hamza o gün avdan dönüyordu; yayı omzundaydı. Her avdan dönüşte önce Kâbe'yi tavaf edip sonra evine giderdi. Cariye ona yeğeninin başına gelenleri anlattı. Hz. Hamza öfkelendi ve doğruca Kâbe'de Kureyş'in arasında oturan Ebû Cehil'e gitti. Yayıyla başına vurdu ve “Sen ona sövüyorsun, ben de onun dinindeyim; gücün yetiyorsa bana da söv!” dedi. Ebû Cehil'in kabilesinden bazıları karşılık vermek için kalktı; ancak Ebû Cehil, “Bırakın Ebû Umâre'yi (Hamza'yı), ben onun yeğenine gerçekten kötü söz söyledim” diyerek kendi adamlarını durdurdu.",
         "Hz. Hamza'nın bu sözü, o anki öfke ve yeğenini koruma duygusuyla söylenmişti. Eve döndüğünde ise düşünmeye başladı: Atalarının dinini bırakıp bir sözün arkasına düşmüştü; bu doğru muydu? Rivayete göre günlerce şüphe içinde kaldı. Sonunda Kâbe'ye gidip Allah'a dua etti: “Eğer bu doğruysa kalbime sevdir; değilse beni bu durumdan kurtar.” Allah onun kalbini imana açtı. Peygamberimiz'e gelip durumunu anlattı ve gerçekten Müslüman oldu. Bazı rivayetlere göre bu, peygamberliğin altıncı yılında gerçekleşti; kaynaklarda farklı tarihler de geçer.",
         "Hz. Hamza'nın Müslüman olması, Mekke'de baskı altındaki Müslümanlar için büyük bir moral kaynağı oldu. Kureyş onun gücünü ve ağırlığını bildiği için Peygamberimiz'e ve Müslümanlara karşı yaptıkları eziyeti bir süre azalttı. Rivayetlere göre, Hz. Ömer de çok kısa bir süre sonra Müslüman oldu ve bu iki olay Müslümanların Mekke'de daha rahat nefes almasını sağladı.",
         "Hz. Hamza, hicretten sonra Medine'de de Peygamberimiz'in yanında yer aldı. Bedir'de Müslümanların sancaktarlarından ve en cesur savaşçılarından biri olarak dövüştü; Kureyş'in ileri gelenlerinden bazılarının onun elinde öldüğü anlatılır. Uhud Savaşı'nda ise Mekkelilerin kölesi Vahşî b. Harb'in mızrağıyla şehit düştü. Vahşî, Hind'in vaadi üzerine bu işi üstlenmişti ve Hz. Hamza'yı pusudan yakaladığı anlatılır. Vahşî, Mekke'nin fethinden sonra Müslüman oldu.",
         "Peygamberimiz yeğeni ve amcası Hamza'nın şehit edilmesine çok üzüldü. Rivayete göre onun naaşını gördüğünde derin bir acı duydu. Uhud'da şehit düşen sahabîlerle birlikte Hz. Hamza'ya da cenaze namazı kılındı. Peygamberimiz, onu “Seyyidü'ş-şühedâ” (şehitlerin efendisi) olarak anmıştır. Ona ayrıca “Allah'ın ve Resûlü'nün arslanı” lakabı verilmiştir.",
         "Hz. Hamza'nın Müslüman oluşu, Peygamberimiz'in en zor yıllarından birinde gerçekleşti. Hicretten önce Müslümanlar ağır baskı görüyor, yeni Müslüman olanlar zorluk çekiyordu. Hamza'nın İslâm'a girmesi, Kureyş'in Müslümanlara karşı kolay cesaret göstermesini engelledi. Peygamberimiz bu desteği, Allah'ın lütfu olarak gördü.",
         "Hz. Hamza'nın şehadeti de Müslümanlar için büyük bir sarsıntı oldu. Uhud'dan sonra Peygamberimiz, şehitlerin definleri sırasında Hamza'nın cenazesi başında uzun süre durdu; Allah'a şükredip onun için dua etti. Hamza'nın kabri, Uhud şehitliğinde bugün de ziyaret edilir.",
         "Bu hikâyenin dikkat çeken yanı, Hz. Hamza'nın ilk adımının kuru bir öfke, hatta yeğenine duyduğu yakınlık olmasına rağmen, sonrasında samimi bir arayışla gerçek imana ulaşmasıdır. Hidayet, çoğu zaman insanın niyetini ve arayışını gördüğü anda Allah'ın lütfuyla gelir. Hz. Hamza sonunda hayatını, Müslüman olduğu dinin uğrunda vermiştir.",
     ],
     "dersler": ["Haksızlığa karşı durmak ve mazlumun yanında olmak gerekir.", "Başlangıçtaki öfke, samimi arayışla hidayete dönüşebilir.", "Aile bağları ve vefa, yiğitliğin parçasıdır.", "İman edince fedakârlık da başlar; kuvvet hakkın hizmetine verilmelidir.", "Hidayet Allah'ın lütfudur; samimi arayış ve dua kapıyı açar."]},
    {"id": "bahira", "tur": "dini", "emoji": "☁️", "ad": "Rahip Bahîrâ ve Küçük Muhammed", "kaynak": "Siyer (İbn İshak); Tirmizî",
     "ozet": [
         "Peygamberimiz (s.a.v.) küçük yaşta öksüz kaldı. Babası Abdullah doğumundan önce vefat etmişti; annesi Âmine altı yaşındayken, dedesi Abdülmuttalib ise sekiz yaşındayken hayata veda etti. Bundan sonra amcası Ebû Tâlib onu himayesine aldı. Ebû Tâlib, yeğenini çok sever, onu kendi çocuklarından ayırmazdı. Peygamberimiz'in bu ilk yıllarında Mekke'de dürüst ve güvenilir bir çocuk olarak tanınmaya başladığı kaynaklarda anlatılır.",
         "Siyer kaynaklarına göre on iki yaşlarındayken Ebû Tâlib, ticaret için Şam'a gidecek bir Kureyş kervanıyla yola çıkmak istedi. Peygamberimiz'i yanında götürmek niyetinde değildi; fakat çocuğun ondan ayrılmak istemediğini görünce onu da yanına aldı. Kervan, Şam topraklarında Busrâ'ya yaklaşırken bir olay yaşandı. Bu hikâyeyi İbn İshak, İbn Sa'd ve Tirmizî gibi kaynaklar nakleder.",
         "Busrâ'da Bahîrâ adlı bir rahip, kilisesinde bulunuyordu. Rivayete göre eski kitaplardan edindiği bilgilere dayanarak gelecekte bir peygamberin çıkacağını biliyordu. Kervanın yaklaştığını görünce, bir bulutun içlerinden bir çocuğu gölgelediğini fark etti; kervan bir ağacın altında konaklayınca ağacın dalları çocuğun üzerine eğildi. Bahîrâ bu manzaraya çok şaşırdı ve kervan halkına bir ziyafet hazırlayıp hepsini davet etti.",
         "Genç Muhammed eşyaların başında kalmıştı. Bahîrâ, kafilede aradığı işaretleri göremeyince “Aranızdan hiç kimse kalmadı mı?” diye sordu; Kureyşliler küçük bir çocuğun eşyaların başında olduğunu söyleyince onu çağırttı. Çocuk gelince Bahîrâ ona dikkatle baktı, hâlini sordu, omuzları arasındaki peygamberlik işaretine (nübüvvet mührü) baktı. Sonra Ebû Tâlib'e, “Bu çocuk âlemlerin efendisidir; Allah onu âlemlere rahmet olarak gönderecek” dedi. Kervandakiler bu sözü işitince şaşırdılar.",
         "Bahîrâ, Ebû Tâlib'e yeğenini Şam'a götürmemesini, çünkü orada bu işaretleri tanıyıp ona zarar vermek isteyecek kimselerin bulunabileceğini söyledi. Rivayetlerde Rumlardan ve Yahudilerden bahsedilir. Ebû Tâlib bu tavsiye üzerine ticaretini kısa tuttu ve Mekke'ye döndü. Bu olay, Peygamberimiz'in henüz çocukken özel bir koruma altında bulunduğunu gösteren siyer rivayetlerinden biri olarak anlatılır.",
         "Bu rivayetin sağlamlığı konusunda âlimler ihtiyatlı davranmışlardır. Tirmizî rivayeti “hasen-garîb” saymış, ancak bazı hadis âlimleri, rivayetteki bazı ayrıntıları eleştirmiştir. Örneğin rivayette Ebû Bekir ve Bilâl'in o yolculukta Peygamberimiz'le birlikte bulunduğu ifade edilir; oysa o tarihte Ebû Bekir henüz çocuk yaştaydı ve Bilâl de Peygamberimiz'le yolculuk edecek konumda değildi. Bu yüzden olay hadis olarak değil, siyer rivayeti olarak kabul edilir ve ayrıntıları kesin bilgi olarak sunulmaz.",
         "Bunun yanı sıra ehl-i kitap âlimlerinin kitaplarındaki işaretlerden hareketle gelecek peygamber hakkında bilgi sahibi olması, Kur'an'daki bir ifadeyle de örtüşür: Kur'an, Ehl-i kitabın bu peygamberi kendi çocuklarını tanıdıkları gibi tanıdıklarını bildirir (Bakara, 146). Yine de Peygamberimiz'in peygamberliği, bu tür rivayetlere değil, Allah'ın vahyine dayanır; vahiy çok daha sonra, kırk yaşında geldi.",
         "Bahîrâ'nın Ebû Tâlib'e verdiği öğüt, bir amcanın yeğenine duyduğu sorumluluğu da hatırlatır. Ebû Tâlib, ileriki yıllarda Peygamberimiz'i tebliğ döneminde Kureyş'in baskılarına karşı koruyan kişi oldu; peygamberliğe inanmadığı hâlde yeğenini yalnız bırakmadı. Bu, çocukluğunda gördüğü ilgi ve sevginin sonraki hayata yansıyan bir sonucu olarak da okunabilir.",
         "Bu hikâyeyi anlatırken dikkat edilmesi gereken nokta, olayın Kur'an'da geçmeyen, siyer rivayetlerinde aktarılan bir olay olmasıdır. Dolayısıyla “rivayete göre” ifadesiyle anlatılması doğru olur. Bir de şu söylenebilir: Bahîrâ'nın tavsiyesinin ardından Ebû Tâlib'in yeğenini Şam'a götürmeyip geri dönmesi, olayın güvenli ve temkinli bir şekilde sonuçlandığını gösterir.",
         "Peygamberimiz Mekke'ye döndükten sonra çocukluk ve gençlik yıllarında “el-Emîn” (güvenilir) diye anıldı. Gençliğinde de Hz. Hatice adına ticaret için Şam'a gitti; dürüstlüğü ve güvenilirliği bu yolculuklarda da dikkat çekti. Bu hikâye, Peygamberimiz'in peygamberlikten önceki hayatının da ahlâk ve emanet örneği olduğunu hatırlatır.",
     ],
     "dersler": ["Allah, peygamberini çocukluğundan itibaren korur ve hazırlar.", "Çocuğu korumak ve gözetmek aile büyüklerinin görevidir.", "İlim sahibi insanlar hakikatin işaretlerini fark eder.", "Rivayetleri aktarırken kaynağın sağlamlığına dikkat edilmelidir.", "Öksüzü sahiplenmek, Peygamber ahlâkına uygun bir davranıştır."]},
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
         "Hasan ve Hüseyin, Peygamberimiz (s.a.v.)'in kızı Hz. Fâtıma ile Hz. Ali'nin çocuklarıdır. Hasan hicretin üçüncü, Hüseyin dördüncü yılında dünyaya geldi. Peygamberimiz'in erkek çocukları küçük yaşta vefat ettiği için bu torunlar ona çok yakındı; Peygamberimiz onları sık sık kucağına alır, öper, koklar ve onlarla ilgilenirdi. Buhârî'de, Peygamberimiz'in onlar için “Onlar benim dünyadaki reyhanlarımdır” (güzel kokulu çiçeklerimdir) buyurduğu rivayet edilir.",
         "Bera b. Âzib'in rivayet ettiği ve Buhârî ile Müslim'de yer alan bir hadiste Peygamberimiz, Hz. Hasan'ı omzuna alıp şöyle dua etti: “Allah'ım, ben bunu seviyorum; sen de onu sev ve onu sevenleri de sev.” Bu dua, Peygamberimiz'in çocuklara sevgisinin yalnız bir duygu değil, onlar için hayır dileme olduğunu gösterir.",
         "Nesâî ve Ahmed b. Hanbel'de anlatılan olaya göre Peygamberimiz namaz kıldırırken secdeye vardı; torunlarından biri, Hasan ya da Hüseyin, gelip sırtına çıktı. Peygamberimiz çocuk kendiliğinden inene kadar secdeyi uzattı. Namazdan sonra sahabîler, “Ya Resûlallah, secdeyi o kadar uzattın ki bir şey oldu sandık” deyince şöyle buyurdu: “Oğlum bana binmişti; ihtiyacını gidermeden onu aceleye getirmek istemedim.” Yine Buhârî'de, Peygamberimiz'in kızı Zeynep'in kızı Ümâme'yi namazda omuzunda taşıdığı, secdeye varırken indirip kalkarken yeniden aldığı bildirilir.",
         "Ebû Dâvûd ve Tirmizî'deki bir rivayette, Peygamberimiz hutbe okurken kırmızı gömlekleriyle yürüyen iki çocuğun tökezleyip düştüğünü gördü. Hutbeyi kesip minberden indi, onları kucağına aldı ve şöyle buyurdu: “Allah doğru söylemiştir: ‘Mallarınız ve çocuklarınız ancak bir imtihandır’ (Teğâbün, 15). Bu iki çocuğun yürürken düştüğünü görünce sabredemedim.” Bu rivayet, çocuğa gösterilen şefkatin dini bir görev olduğunu, aynı zamanda çocuğun bir imtihan vesilesi olduğunu da hatırlatır.",
         "Buhârî ve Müslim'deki bir hadise göre Peygamberimiz Hasan'ı öperken yanında oturan Akra' b. Hâbis, “Benim on çocuğum var, hiçbirini öpmedim” dedi. Peygamberimiz ona baktı ve “Merhamet etmeyene merhamet olunmaz” buyurdu. Müslim'deki rivayette ise, “Allah kalbinden merhameti çıkarmışsa ben ne yapabilirim?” cümlesi geçer. Bu söz, merhametin imanın ve ahlâkın temel özelliklerinden olduğunu gösterir.",
         "Bir keresinde Hz. Hasan, zekât hurmalarından birini ağzına attı. Peygamberimiz hemen “Kıh kıh! At onu! Bizim sadaka yemediğimizi bilmez misin?” diyerek onu uyardı (Buhârî). Bu olay, Peygamberimiz'in sevgisinin eğitimle birlikte yürüdüğünü gösterir: çocuğu şımartmadan, doğru davranışı da güler yüzle öğretirdi.",
         "Peygamberimiz Hasan için bir keresinde minberdeyken, “Bu oğlum seyyiddir; Allah onun vasıtasıyla Müslümanların iki büyük topluluğu arasını düzeltecektir” buyurdu (Buhârî). Bu söz, ileride Hz. Hasan'ın hilâfeti Hz. Muâviye'ye devrederek Müslümanlar arasında kan dökülmesini önlemesiyle gerçekleşmiş sayılır. Peygamberimiz ayrıca, “Hasan ve Hüseyin cennet gençlerinin efendileridir” buyurmuştur (Tirmizî).",
         "Hz. Peygamber'in torunlarıyla ilişkisi, sadece onları sevmekle kalmaz; onları toplumun gözü önünde sevgiyle sahiplenmesini de içerir. Bu, o dönemde yaygın olan sert baba ve dede tutumunun tersine, çocuğa değer veren bir yaklaşımdır. Aynı zamanda Peygamberimiz çocuklara kısa dualar ve güzel sözler öğretir, onları ibadete alıştırırdı.",
         "Hasan ve Hüseyin büyüdükçe Peygamberimiz'in ahlâkını ve ilmini örnek aldılar. Peygamberimiz vefat ettiğinde Hasan yedi, Hüseyin altı yaşlarındaydı. Bu kısa süre içinde onlara gösterilen sevgi ve verilen dualar, Müslümanların hafızasında kalıcı olmuştur.",
         "Bu rivayetler, Peygamberimiz'in bir peygamber ve devlet başkanı olmasına rağmen çocuklarla ilgilenmeye vakit ayırdığını ve onlara sevgiyle yaklaştığını gösterir. Namazı bile çocuğa göre uzatması, İslâm'da çocuğun kalbine saygı ve merhametin ibadetle çatışmadığını, aksine onun bir parçası olduğunu anlatır. Hz. Hüseyin ise yıllar sonra Kerbelâ'da şehit düşmüştür; Müslümanlar onu ve Ehl-i Beyt'i sevgi ve saygıyla anarlar.",
     ],
     "dersler": ["Çocuklara sevgi göstermek, onları öpüp koklamak sünnettir.", "Merhamet, ahlâkın ve imanın temelidir.", "Büyüklük, çocuğa tahammül ve şefkat gösterebilmektir.", "Sevgi, doğru davranışı güler yüzle öğretmekle birleşmelidir.", "Çocuklar için dua etmek ve onlara vakit ayırmak ebeveynin görevidir."]},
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
         "Peygamberimiz (s.a.v.) Buhârî ve Müslim'de geçen bir hadiste İsrâiloğulları'ndan Cüreyc adlı bir kulun hikâyesini anlatır. Cüreyc ibadete düşkün biriydi ve kendine ait bir ibadethane yapmıştı. İnsanlardan uzak, Allah'a ibadetle meşgul olurdu. Bu yönüyle İsrâiloğulları arasında saygı gören biri hâline gelmişti.",
         "Bir gün Cüreyc namaz kılarken annesi geldi ve “Cüreyc!” diye seslendi. Cüreyc kendi kendine “Ey Allah'ım, annem ve namazım” dedi ve namazına devam etti; annesine cevap vermedi. Annesi ertesi gün ve sonraki gün de aynı şekilde çağırdı; her seferinde aynı sonuç oldu. Annesi sonunda gücendi ve şöyle dedi: “Allah'ım, fâhişelerin yüzünü görmeden onu ölüm almasın.” Peygamberimiz'in bildirdiğine göre annesi kızgınlıkla bu sözü söylemişti, ama bu dua kabul edildi.",
         "Hadise göre ana baba duası mazlumun duası gibidir: Peygamberimiz, “Üç dua vardır ki bunların kabul olduğunda şüphe yoktur: mazlumun duası, yolcunun duası ve babanın evlada duası” buyurmuştur (Ebû Dâvûd, Tirmizî). Cüreyc'in kendini adadığı ibadet ona hak ettiği yerden fazlasını ve annesine karşı yükümlülüğünü unutturmuştu.",
         "İsrâiloğulları arasında Cüreyc'in ibadeti çok konuşuluyordu. Bir fâhişe, o güzelliğiyle bilinen kadın, “İsterseniz onu ben fitneye düşürürüm” dedi ve Cüreyc'e yaklaştı. Cüreyc ona iltifat etmedi. Kadın bir çobanla birlikte olup hamile kaldı ve doğurduğu çocuğu Cüreyc'e yükledi. Halk öfkelendi, ibadethanesini yıktı, Cüreyc'i bağlayıp kadının yanına getirdi ve ona hakaretler etti.",
         "Cüreyc önce namaz kıldı, ardından Allah'a dua etti. Sonra çocuğa dokunup, “Ey çocuk, baban kim?” diye sordu. Bebek Allah'ın izniyle konuştu: “Babam falan çobandır.” Bunun üzerine halk pişman oldu, Cüreyc'in yüzünü öpmek istedi ve ibadethaneyi altından yapmayı teklif etti; Cüreyc, “Hayır, eskisi gibi topraktan yapın” dedi. Böylece iftiranın arkasındaki gerçek, Allah'ın bir mucizesiyle ortaya çıktı.",
         "Hadise göre beşikte konuşan üç bebekten biri de bu çocuktur; diğerleri Îsâ (a.s.) ve başka bir Beni İsrail bebeğidir. Hadisin devamında, bir kadının emzirirken yanından geçen gösterişli bir binicinin görünümüne bakıp çocuğuna, “Allah'ım, oğlumu onun gibi yapma” demesi, bebeğin ise “Allah'ım, beni onun gibi yap” diye konuşması anlatılır; sonra iftira edilen ve dövülen bir cariye için de bebeğin, annesine, “Allah'ım, beni onun gibi yapma; zira o kadın zulme uğratılıyor” demesi bunlar arasında zikredilir. Her olayda Allah mazluma yardım ediyordu.",
         "Bazı âlimler, bu hadisten nafile namaz kılan birinin anne babası çağırınca namazı kesip cevap vermesinin gerektiği sonucunu çıkarmıştır; çünkü anne babaya itaat ve iyilik farzdır, nafile ibadet ise ertelenebilir. Kur'an'da mealen, “Rabbin, yalnız kendisine kulluk etmenizi ve ana babaya iyilik etmenizi emretti; ‘öf’ bile deme” buyrulur (İsrâ, 23). Cüreyc'in kusuru, niyetinin ibadet olmasına rağmen annesinin hakkını göz ardı etmesiydi. Hadisi nakleden âlimler, bunun Cüreyc'in ibadetinde bir eksiklik değil, hakların sıralanmasında bir hata olduğunu belirtir.",
         "Hadisin Buhârî'deki anlatımında, Cüreyc'in daha sonra bir kez daha benzer bir imtihandan geçtiği de aktarılır: Annesi onun için bir başka seferde de dua etmiş, Cüreyc bu duanın kabul edildiğini görünce annesinin hakkını daha iyi anlamıştır. Bu rivayetler, annenin evlada duasının ne denli güçlü olduğunu vurgular. Âlimler, bu hadisi aynı zamanda “fitne anlarında sabır ve Allah'a sığınma”nın örneği olarak da okurlar.",
         "Hadisin bir diğer mesajı, Allah'ın iftiraya uğrayan salih kulunu mutlaka kurtaracağıdır. Cüreyc, annesinin kalbini kırmanın sonucunu bir sınavla yaşadı; fakat içtenlikle Allah'a yöneldiği için Allah onu aklayıp iftiracıları utandırdı. Anne baba hakkının ibadetle birlikte gözetilmesi gerektiği, bu hadisin en belirgin dersidir.",
     ],
     "dersler": ["Anne babaya hürmet, nafile ibadetten önce gelir.", "Anne babanın duası ve beddası kabule yakındır; onları incitmekten kaçınmak gerekir.", "Allah iftiraya uğrayan salih kulunu korur.", "İbadet, başka hakların ihmaline gerekçe olamaz.", "Güçlük anında samimi dua ve Allah'a yönelmek kurtuluş sebebidir."]},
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
         "Peygamberimiz (s.a.v.), Mekke'de müşriklerin baskısı artınca Allah'ın izniyle Medine'ye hicret etti. Yol boyunca Sevr Mağarası'nda üç gün kaldı, ardından Hz. Ebû Bekir ile birlikte Medine yoluna çıktı. Rebîülevvel ayında Medine yakınlarındaki Kuba'ya ulaştı ve orada birkaç gün (rivayetlere göre dört gün) kaldı. Burada, İslâm'ın ilk mescidi kabul edilen Kuba Mescidi'ni kurdu. Tevbe sûresinin 108. âyeti, “ilk günden takva üzerine kurulan mescit”ten söz eder ve âlimlerin çoğu bu ifadeyi Kuba Mescidi için anlamıştır.",
         "Sonra Peygamberimiz Medine'ye doğru yola çıktı. Cuma günü Beni Sâlim b. Avf yurdunda, Ranûnâ vadisinde ilk Cuma namazını kıldırdı. Ardından devesi Kasvâ'ya binerek Medine'ye girdi. Medineliler günlerdir bu anı bekliyordu; çocuklar ve kadınlar sevinç içinde yollara dökülmüş, “Tâlea'l-bedru aleynâ” gibi şarkılarla onu karşıladığı rivayet edilir.",
         "Her kabile devenin yularını tutup “Bize gel, burada kal; canımız, malımız emrinde” diyordu. Peygamberimiz hepsine teşekkür etti ve “Devenin yolunu serbest bırakın; o emir almıştır” buyurdu. Deve bir süre yürüdü, sonra Mescid-i Nebevî'nin bugünkü yerine çöktü. Peygamberimiz hemen inmedi; deve kalkıp biraz ilerledi, sonra geri dönüp aynı yere çöktü. Peygamberimiz de o zaman devenin yanına indi ve “Burası, inşallah menzilimizdir” buyurdu.",
         "Mescidin yeri, Es'ad b. Zürâre'nin himayesinde bulunan Sehl ve Süheyl adlı iki yetim çocuğa ait bir hurma kurutma yeriydi. Çocuklar yeri hediye etmek istedi; Peygamberimiz kabul etmeyip karşılığını ödemek istedi. Rivayete göre yer on dinara satın alındı ve parası Hz. Ebû Bekir tarafından ödendi. Peygamberimiz ise devenin çöktüğü yere en yakın evde, Ebû Eyyûb el-Ensârî'nin evinde misafir oldu ve yaklaşık yedi ay orada kaldı. Ebû Eyyûb, onu ağırlamaktan büyük sevinç duymuştu.",
         "Mescidin inşasına bizzat Peygamberimiz katıldı. Sahabîlerle beraber kerpiç ve taş taşıdı; yüklerini sırtında taşırken, “Bu yük Hayber'in yükü değil; Rabbimiz katında daha temiz, daha pâk bir yüktür” buyurduğu rivayet edilir. Çalışırken şu sözleri söylüyorlardı: “Allah'ım, hayır ancak ahiret hayrıdır; Ensâr'a ve Muhâcirler'e merhamet et.” (Buhârî) Direkler hurma kütüklerinden yapıldı, çatı hurma dallarıyla örtüldü, zemin ise çıplak topraktı. Yağmur yağınca çatının sızdığı, namaz kılanların alnına çamur bulaştığı hadislerde anlatılır.",
         "İlk zamanlarda kıble Kudüs'teki Mescid-i Aksâ'ya doğruydu; hicretin on altıncı ya da on yedinci ayında Bakara sûresindeki âyetle kıble Kâbe'ye çevrildi. Mescidin yanında Peygamberimiz'in eşleri için küçük odalar yapıldı. Ezan da bu dönemde teşrî edildi; Abdullah b. Zeyd'in rüyası üzerine Bilâl ezan okumaya başladı.",
         "Mescid-i Nebevî yalnız namaz kılınan bir yer değildi. Orası aynı zamanda eğitim yeri, danışma merkezi, elçileri kabul yeri, hasta ve yoksulların barınağıydı. Evi barkı olmayan Muhâcirlerden bir grup, “Suffe ehli” olarak mescidin gölgeliğinde kalıp ilim öğreniyordu. Ebû Hureyre de bu gruptandı. Peygamberimiz ayrıca Muhâcirler ile Ensâr arasında kardeşlik (muâhât) tesis etti; Ensârdan Sa'd b. Rebî', Muhâcir Abdurrahmân b. Avf'a malının yarısını teklif etti, Abdurrahmân ise “Allah malını ve ailene bereketlendirsin, bana çarşının yolunu göster” diyerek çalışmayı tercih etti (Buhârî).",
         "Mescid-i Nebevî'nin yapılması, Medine'de İslâm toplumunun örgütlenmesinin ilk adımıydı. Peygamberimiz bu mescidin etrafında ilk anayasa niteliğinde sayılan Medine Vesikası'nı da düzenledi; böylece Müslümanlar, Yahudi kabileleri ve diğer gruplar arasında hak ve görevler belirlendi. Bu metin, farklı toplulukların bir arada barış içinde yaşayabilmesini amaçlıyordu.",
         "Mescidin sadeliği de ayrıca dikkat çekicidir. Hurma dalından çatısı, kerpiç duvarları ve toprak zemini vardı; bu sadelik, ibadetin gösterişle değil, samimiyetle yapılmasının sembolüydü. Zamanla Mescid-i Nebevî genişletildi ve bugün Müslümanların en kutsal mekânlarından biri hâline geldi.",
         "Medine'nin eski adı Yesrib'di; Peygamberimiz'in gelişiyle şehir “Medînetü'n-Nebî” (Peygamber şehri), kısaca Medine olarak anılmaya başladı. Bu hikâye, yeni bir toplumun temelinin ibadet, kardeşlik ve çalışma üzerine atıldığını gösterir. Aynı zamanda başında bulunan kişinin kendisini diğerlerinden üstün tutmadan, çalışmanın tam ortasında yer aldığını da anlatır.",
     ],
     "dersler": ["Önder, çalışmada ve zorlukta herkese örnek olmalıdır.", "Mescit; ibadetin, ilmin ve dayanışmanın merkezidir.", "Allah'ın emrine teslim olmak, kişisel tercihlerin üstündedir.", "Kardeşlik, toplumun temelini sağlamlaştırır.", "Yetim hakkına titizlikle riayet edilmelidir."]},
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
    {"id": "zemzem", "tur": "dini", "emoji": "💧", "ad": "Zemzem'in Hikâyesi", "kaynak": "Buhârî, Enbiyâ 9; İbrâhim, 37; Bakara, 158",
     "ozet": [
         "Zemzem'in hikâyesi, Hz. İbrâhim'in eşi Hz. Hâcer'in ve oğulları İsmâil'in Mekke'de yaşadıkları imtihanla başlar. Bu anlatımın ayrıntıları Buhârî'nin Enbiyâ bölümündeki uzun bir hadisinde, İbn Abbâs'tan nakledilir. Kur'an'da ise İbrâhim sûresi 37. ayette, İbrâhim'in bu dönemdeki duası yer alır.",
         "Hz. İbrâhim, Allah'ın emriyle eşi Hâcer'i ve henüz süt çağındaki oğlu İsmâil'i, o gün hiç ekin, su ve insan bulunmayan Mekke vadisine götürdü. Kâbe'nin bulunduğu yerin yakınında, büyük bir ağacın altına onları bıraktı. Yanlarına bir torba hurma ve bir kırba su koydu, sonra geri dönmeye başladı.",
         "Hâcer peşinden gitti ve \"Ey İbrâhim, bizi bu vadide, yanında hiçbir şey olmayan yerde bırakıp nereye gidiyorsun?\" diye sordu. Birkaç kez sorduğu hâlde İbrâhim cevap vermedi. Sonunda Hâcer, \"Bunu sana Allah mı emretti?\" dedi. İbrâhim, \"Evet\" deyince, \"O hâlde bizi zâyi etmez\" diyerek geri döndü. Bu cümle, tevekkülün en açık örneklerinden biri sayılır.",
         "İbrâhim, vadinin görünmediği bir yere gelince Kâbe'ye doğru döndü ve ellerini kaldırıp mealen şöyle dua etti: \"Rabbimiz, ben çocuklarımdan bir kısmını, ekin bitmeyen bir vadide, senin kutsal evinin yanına yerleştirdim. Rabbimiz, namazı dosdoğru kılsınlar diye. İnsanlardan bir kısmının gönlünü onlara meylettir, onları ürünlerle rızıklandır, belki şükrederler.\" (İbrâhim, 37)",
         "Hâcer, çocuğunu emzirdi ve kırbadaki sudan içti. Su tükenince kendisi de, oğlu da susadı. İsmâil'in hâli kötüleşince Hâcer çocuğa bakamadı. Kendisine en yakın dağ olan Safâ'ya çıktı, vadiye bakıp birini görebilir miyim diye etrafa göz gezdirdi. Kimseyi göremeyince aşağı indi, vadiye gelince elbisesinin eteğini kaldırıp zor durumdaki insan gibi koşarak vadiyi geçti, Merve'ye ulaştı. Orada da bakındı, kimseyi göremedi. Bunu yedi kez tekrarladı.",
         "Peygamberimiz (s.a.v.) bu olayı anlatırken, \"İşte insanların Safâ ile Merve arasında yaptığı sa'y bundandır\" buyurmuştur. Hac ve umrede yapılan sa'y, Hz. Hâcer'in bu çabasının hatırasını yaşatır. Bakara sûresi 158. ayette Safâ ile Merve'nin Allah'ın şiarlarından olduğu bildirilir.",
         "Hâcer son defa Merve'deyken bir ses işitti ve \"Sus\" dedi, sonra tekrar dikkatle dinledi. \"Sesini duyurdun, eğer sende bir yardım varsa bize yardım et\" dedi. Bir de baktı ki, Zemzem'in bulunduğu yerde bir melek vardı. Hadise göre melek, topuğuyla (veya kanadıyla) yeri eşeledi ve su fışkırdı. Hâcer suyu çevreleyip havuz hâline getirmeye başladı, avucuyla kırbasını doldurdu. Su avuçla alındıkça daha çok kaynıyordu.",
         "Peygamberimiz (s.a.v.) bunun üzerine, \"Allah Ümmü İsmâil'e rahmet etsin. Eğer Zemzem'i kendi hâline bıraksaydı (ve avuçla havuz yapmasaydı), akıp giden bir pınar olurdu\" buyurmuştur. Hâcer bu sudan içti, çocuğunu emzirdi. Melek ona, \"Zayi olmaktan korkmayın, burası Allah'ın evidir. Bu çocuk ve babası onu inşa edecek. Allah ehlini zâyi etmez\" dedi.",
         "Bir süre sonra Cürhüm kabilesinden bir grup, yolculuk esnasında kuşların bir yerde dolaştığını gördü. Orada su olabileceğini düşünüp birini gönderdiler. Zemzem'i gördüklerinde Hâcer'den yanında kalmak için izin istediler. Hâcer, su üzerinde hak talep etmemeleri şartıyla izin verdi. Böylece Mekke'de yerleşim başladı. İsmâil bu kabilenin arasında büyüdü, Arapçayı onlardan öğrendi ve onlardan bir kadınla evlendi.",
         "Zemzem hakkında hadislerde de bilgiler vardır. Ebû Zer (r.a.) hadisinde Peygamberimiz Zemzem için, \"Muhakkak ki o mübarektir, doyurucu bir yiyecektir\" buyurmuştur (Müslim). Zemzem'in ayağa kalkıp doyasıya içilmesi ve içerken dua edilmesi, hacılar arasında yaygın bir âdettir.",
         "Rivayete göre Zemzem, sonraki dönemlerde bir süre kapanmış, Peygamberimizin dedesi Abdülmuttalib tarafından yeniden bulunmuştur. Bu bilgi siyer kaynaklarında anlatılır, hadis kaynaklarındaki kadar kesin ayrıntıya sahip değildir. Günümüzde Zemzem, Mescid-i Harâm'da Kâbe'nin yakınında yer alır ve hac mevsiminde dünyanın her yerinden gelen müminler tarafından içilir.",
     ],
     "dersler": ["Allah'a tevekkül edenleri zâyi etmez.", "Çalışmak ve çabalamak tevekkülün parçasıdır; Hâcer koştu, Allah yardım etti.", "Sa'y, bir annenin çaresizlik içindeki duasının ve çabasının hatırasıdır.", "Allah'ın verdiği nimeti kıymetini bilerek kullanmak gerekir.", "Zor durumda ümit kesmemek ve Allah'a sığınmak."]},
    {"id": "isabesik", "tur": "sure", "emoji": "👶", "ad": "Hz. Îsâ'nın Beşikte Konuşması ve Mucizeleri", "kaynak": "Meryem, 16-34; Âl-i İmrân, 45-49; Mâide, 110-115",
     "ozet": [
         "Hz. Îsâ'nın dünyaya gelişi başlı başına bir ibret konusudur. Kur'an, annesi Hz. Meryem'in ailesinin adanmışlığını, onun Allah'a yönelip ibadete çekilen temiz bir hayat sürdüğünü anlatır. Meryem sûresi, Meryem'in ailesinden ayrılıp doğu tarafında bir yere çekildiğini, kendisiyle insanlar arasına bir perde çektiğini bildirir. Bu sırada Allah ona Cebrâil'i gönderdi ve ona temiz bir oğul müjdesi verdi.",
         "Meryem şaşkınlıkla, kendisine hiçbir erkeğin dokunmadığını ve iffetsiz biri olmadığını söyledi. Cebrâil, bunun Rabbi için kolay olduğunu, çocuğu insanlara bir delil ve kendinden bir rahmet kılacağını bildirdi. Âl-i İmrân sûresinde melekler, Meryem'e Allah'tan bir kelimeyle müjdelendiğini söyler. Çocuğun adı Meryem oğlu Mesîh Îsâ'dır; dünyada da âhirette de itibarlı ve Allah'a yakın kılınanlardandır. Ayet mealen şöyledir: Beşikteyken de yetişkinken de insanlara konuşacak ve salihlerden olacaktır.",
         "Doğum vakti yaklaşınca Meryem bir hurma ağacının dibine sığındı. Kur'an onun bu anda yaşadığı sıkıntıyı gizlemez. Meryem, keşke bundan önce ölseydim de unutulup gitseydim, diye dert yandı. Mealen, ona aşağısından bir ses geldi: Üzülme, Rabbin senin alt tarafında bir su akıntısı var etti. Hurma dalını kendine doğru silkele, üzerine taze hurmalar düşsün. Ye, iç, gözün aydın olsun.",
         "Meryem, kavminin bu durumu nasıl karşılayacağını biliyordu. Allah ona, bir insan görürse, Rahman için oruç adadığını, bugün hiç kimseyle konuşmayacağını söylemesini bildirdi. Çocuğuyla kavmine döndüğünde insanlar sert tepki gösterdi. Mealen şöyle dediler: Ey Meryem, gerçekten çok çirkin bir şey yaptın. Ey Hârûn'un kızkardeşi, baban kötü bir adam değildi, annen de iffetsiz değildi.",
         "Meryem cevap vermedi, yalnızca çocuğu işaret etti. Kavmi şaşırdı ve beşikteki bir çocukla nasıl konuşacaklarını sordu. İşte o anda Hz. Îsâ konuştu. Mealen şöyle dedi: Ben Allah'ın kuluyum. O bana kitap verdi ve beni peygamber yaptı. Nerede olursam olayım beni bereketli kıldı. Yaşadığım sürece bana namazı ve zekâtı emretti. Beni annesine iyilik eden biri yaptı, zorba ve bahtsız yapmadı.",
         "Bu ilk sözlerin en dikkat çekici yanı, çocuğun kendisini bir tanrı veya Allah'ın oğlu olarak değil, Allah'ın kulu olarak tanıtmasıdır. Meryem sûresi şöyle devam eder: Doğduğum gün, öleceğim gün ve diri olarak kaldırılacağım gün selâm benim üzerimedir. Âyetler, Îsâ'nın Meryem oğlu olduğunu, hakkında tartışanların şüphe ettiği doğru söz olduğunu bildirir. Allah'ın çocuk edinmesinin kendisine yakışmadığını da açıkça belirtir.",
         "Hz. Îsâ büyüyüp peygamberlik görevine başlayınca İsrailoğullarına gönderildi. Âl-i İmrân sûresi 49. ayette, kendisine verilen mucizeler mealen sayılır. Çamurdan kuş şeklinde bir şey yapıp ona üfürür, o da Allah'ın izniyle kuş olurdu. Anadan doğma körü ve alaca hastalığına yakalananı iyileştirir, Allah'ın izniyle ölüyü diriltirdi. Ayrıca insanlara ne yediklerini ve evlerinde neleri biriktirdiklerini haber verirdi. Her mucizenin yanında Allah'ın izniyle ifadesi tekrarlanır; bu, mucizenin kaynağının peygamberin kendisi değil Allah olduğunu gösterir.",
         "Mâide sûresi 110. ayette Allah, kıyamette Îsâ'ya verdiği nimetleri hatırlatır. Onu Ruhülkudüs ile desteklediğini, beşikte de yetişkinken de insanlarla konuştuğunu, ona kitabı, hikmeti, Tevrat'ı ve İncil'i öğrettiğini bildirir. İsrailoğullarının onu öldürmesine engel olduğunu da ekler. Mucizeleri görenlerden inkâr edenlerin, bu apaçık bir büyüden başka bir şey değil, dediği de aynı ayette geçer.",
         "Havârîler, yani Îsâ'nın yakın yardımcıları, Allah'a ve peygamberine iman ettiler ve Müslüman olduklarına şahit olmasını istediler. Mâide sûresi, onların gökten bir sofra indirilmesini istediklerini anlatır. Hz. Îsâ önce Allah'tan korkmalarını söyledi, sonra dua etti. Allah sofrayı indireceğini, ancak bundan sonra inkâr edenin kimseye yapılmamış bir azapla cezalandırılacağını bildirdi. Bu ayrıntıların ötesindeki tefsir rivayetleri ihtilaflıdır; Kur'an'ın bildirdiği ile yetinmek en sağlam yoldur.",
         "Kur'an'ın Hz. Îsâ anlatısı hem Meryem'i hem de Îsâ'yı hak ettikleri saygıyla anar. Müslümanlar onu Allah'ın kulu ve elçisi, Meryem oğlu Mesîh olarak sever. Bu kıssa, Allah'ın kudretinin âdet ve alışkanlıklarla sınırlı olmadığını, iffetli bir kadının iftiradan nasıl korunduğunu ve tevhid çizgisinin bütün peygamberlerde aynı olduğunu gösterir.",
     ],
     "dersler": ["Allah'ın kudreti alışılmış sebeplerle sınırlı değildir.", "İffetli insanları iftiraya karşı Allah korur; sabır ve tevekkül kurtarır.", "Mucizeler Allah'ın izniyledir; peygamberler Allah'ın kuludur.", "Anneye iyilik etmek peygamberlerin ahlakıdır.", "Zor anda Allah'a sığınan kimse yalnız kalmaz."]},
    {"id": "hudhud", "tur": "sure", "emoji": "🦅", "ad": "Hz. Süleymân ve Hüdhüd", "kaynak": "Neml, 15-44; Sebe', 12-14; Sâd, 30-40",
     "ozet": [
         "Allah Teâlâ Hz. Dâvûd ve Hz. Süleymân'a ilim verdi. Neml sûresi, ikisinin de, bizi inanan kullarının birçoğundan üstün kılan Allah'a hamdolsun, dediğini bildirir. Hz. Süleymân babasına vâris oldu ve kendisine kuşların dilinin öğretildiğini söyledi. Bunun Allah'ın açık bir lütfu olduğunu belirtti. Ordusu cinlerden, insanlardan ve kuşlardan oluşuyordu; bunlar düzenli şekilde toplanıp sevk edilirdi.",
         "Bir gün Hz. Süleymân kuşları yoklarken Hüdhüd'ü göremedi. Mealen şöyle dedi: Hüdhüd'ü neden göremiyorum, yoksa kayıplardan mı oldu? Ya onu çok şiddetli bir azaba uğratırım ya keserim ya da bana açık bir delil getirir. Süleymân'ın burada hükmünü, gelecek sebebe bağladığına dikkat edilmelidir. Hüdhüd'ün mazeretini dinlemeden hüküm vermemiştir.",
         "Hüdhüd çok geçmeden geldi ve mealen şöyle dedi: Senin bilmediğin bir şeyi öğrendim. Sana Sebe'den kesin bir haber getirdim. Orada bir kadının onlara hükmettiğini gördüm. Ona her şey verilmiş ve büyük bir tahtı vardır. Onu ve kavmini, Allah'ı bırakıp güneşe secde ederken buldum. Şeytan onlara yaptıklarını süslemiş ve onları doğru yoldan alıkoymuştu.",
         "Hüdhüd'ün sözü bir tevhid hassasiyeti taşıyordu. Gökte ve yerde gizli olanı çıkaran, sakladığınızı ve açıkladığınızı bilen Allah'a secde etmemelerine şaşırıyordu. Kur'an onun Allah'ı anan sözlerini, Arş-ı Azîm'in Rabbi olan Allah'tan başka ilah yoktur, diye aktarır. Küçük bir kuşun tevhid konusundaki bu duyarlılığı, ilmin ve doğru haber vermenin büyüklük veya küçüklükle ölçülmediğini gösterir.",
         "Hz. Süleymân haberi hemen kabul etmedi. Mealen şöyle dedi: Doğru mu söyledin yoksa yalancılardan mı oldun, bakacağız. Sonra Hüdhüd'e bir mektup verdi ve bunu onlara götürmesini, sonra çekilip ne cevap vereceklerini görmesini emretti. Bu, haber alma işinde tahkikin önemini gösterir. Haber, ne körü körüne kabul edilir ne de peşinen reddedilir.",
         "Sebe kraliçesi mektubu alınca ileri gelenlerini topladı. Ona değerli bir mektup atıldığını söyledi. Mektup Süleymân'dandı ve Bismillâhirrahmânirrahîm ile başlıyordu. İçeriği, bana karşı büyüklenmeyin ve Müslüman olarak bana gelin, şeklindeydi. Kraliçe danışmadan karar vermediğini söyledi. Kavmi güçlü olduklarını, ama emrin ona ait olduğunu belirtti. Kraliçe, krallar bir beldeye girdiklerinde onu bozarlar, diyerek ihtiyatlı davrandı ve bir hediye göndermeye karar verdi.",
         "Süleymân hediyeyi kabul etmedi. Allah'ın ona verdiğinin, onlara verdiklerinden daha hayırlı olduğunu söyledi. Elçilere, kendilerine karşı koyamayacakları ordularla geleceğini bildirdi. Kraliçe sonunda kendisi yola çıkmaya karar verdi. Süleymân bu arada, kraliçe gelmeden tahtının getirilmesini istedi. İlimden bir payı olan biri, gözünü açıp kapayıncaya kadar getireceğini söyledi ve tahtı kendi yanında hazır gördü. Süleymân bunun Rabbinin lütfu olduğunu, kendisini şükür mü nankörlük mü edeceğini denediğini söyledi.",
         "Kraliçe geldiğinde, tahtının tanınmayacak hale getirilmesi emredilmişti. Ona bu senin tahtın mı, diye sorulunca, sanki odur, dedi. Sonra ona köşke girmesi söylendi. Onu görünce derin bir su sandı ve paçalarını sıyırdı. Süleymân bunun camdan döşenmiş bir zemin olduğunu söyledi. Bunun üzerine kraliçe, Rabbim, ben kendime zulmetmişim, Süleymân'la birlikte âlemlerin Rabbi Allah'a teslim oldum, dedi.",
         "Bu kıssada Kur'an, bir peygamberin güç ve ilim sahibi olmasına rağmen nasıl şükür ve tevazu içinde yaşadığını gösterir. Süleymân'ın sözlerinde saltanatın kibri değil, bu Rabbimin lütfundandır, ifadesi vardır. Hüdhüd ise küçük bir varlığın iyi bir haberle büyük bir hakikate vesile olabildiğini hatırlatır.",
         "Kıssanın ayrıntıları hakkında rivayet edilen pek çok bilgi vardır. Kraliçenin adı Kur'an'da geçmez; rivayetlerdeki isimler ve ayrıntılar kesin değildir. Biz ayetlerin bildirdiği ile yetiniriz.",
     ],
     "dersler": ["Küçük görülen biri bile hakikati haber verebilir.", "Haber alınca araştırmak, doğruluğunu tahkik etmek gerekir.", "Güç ve ilim sahibi olmak kibre değil şükre vesile olmalıdır.", "Yöneticinin istişare etmesi ve ihtiyatlı olması akıllılıktır.", "Hak yol ortaya çıkınca teslim olmak kişinin kendi nefsine yaptığı iyiliktir."]},
    {"id": "olumkorku", "tur": "sure", "emoji": "🏚️", "ad": "Ölüm Korkusuyla Yurtlarından Çıkanlar", "kaynak": "Bakara, 243-245",
     "ozet": [
         "Bakara sûresi 243. ayette Allah Teâlâ, Peygamberimize (s.a.v.) hitaben şöyle buyurur: Ölüm korkusuyla binlerce kişi oldukları halde yurtlarından çıkanları görmedin mi? Allah onlara, ölün, dedi. Sonra onları diriltti. Şüphesiz Allah, insanlara karşı lütuf sahibidir, ama insanların çoğu şükretmez. Bu, Kur'an'daki kısa ama düşündürücü kıssalardan biridir.",
         "Ayette geçen kişilerin kim olduğu, hangi dönemde yaşadıkları ve nereden çıktıkları Kur'an'da belirtilmez. Ayrıca kıssa ile ilgili ayrıntılar, ayette yoktur. Bu sebeple konuyu anlatırken Kur'an'ın verdiği bilgiyle yetinmek gerekir. Ayetten anlaşılan şudur: Büyük bir topluluk vardı. Sayıları binlerle ifade edilmiştir. Ölüm korkusuyla yurtlarını bırakıp çıktılar.",
         "Allah onlara, ölün, buyurdu ve onlar öldü. Sonra Allah onları yeniden diriltti. Ayet, bu dirilişin nasıl gerçekleştiğini ve ne kadar sürdüğünü anlatmaz. Dirilen topluluğun sonraki hayatı hakkında da bilgi vermez. Kur'an kıssayı bir tarih ayrıntısı olarak değil, bir ders olarak sunar.",
         "Müfessirler bu olayı farklı şekillerde yorumlamıştır. Rivayete göre bu kişiler İsrailoğullarından bir topluluktu ve bulaşıcı bir hastalıktan ya da savaştan korkarak yurtlarından kaçmışlardı. Bazı rivayetlerde, Hz. Hizkıl adlı bir peygamberin onlar için dua ettiği ve Allah'ın onları dirilttiği de aktarılır. Ancak bunlar kesin bilgi değildir; tefsir kitaplarında farklı görüşler yer alır. Bu yüzden bu ayrıntıları, ancak rivayete göre diyerek anmak doğrudur.",
         "Ayetin vurgusu, ölümden kaçışın mümkün olmadığıdır. İnsan eceli geldiğinde nereye giderse gitsin ölümden kurtulamaz. Kur'an başka bir yerde de, nerede olursanız olun ölüm size yetişir, sağlam kalelerde olsanız bile, buyurur. Burada ise, ölüm korkusunun insanı yurdunu terk etmeye götürdüğü ve buna rağmen ölümün engellenemediği gösterilir.",
         "Kıssanın hemen ardından, Allah yolunda savaşın ve savaşırken Allah'ın işiten ve bilen olduğunun bilinmesi emredilir. Bu bağlam, tefsirciler tarafından kıssanın ibret yönünü açıklamak için kullanılmıştır. Müfessirler, ölüm korkusuyla görevlerinden ve yurtlarından kaçmanın bir kurtuluş getirmeyeceğini, can ve rızkın Allah'ın elinde olduğunu bu bağlamla ilişkilendirmişlerdir.",
         "Sonraki ayette, Allah'a güzel bir borç verecek olanın bunu kat kat artırılmış olarak alacağı bildirilir. Allah daraltır ve genişletir, hepiniz O'na döndürüleceksiniz. Bu da insanın mal ve canıyla ilgili cimriliği ve korkuyu bırakması gerektiğine dikkat çeker. Rızık da ömür de Allah'ın takdirindedir.",
         "Kıssada öne çıkan bir diğer nokta, ayetin sonundaki ifadedir: Allah insanlara karşı lütuf sahibidir. Ölen bir topluluğa yeni bir hayat vermek, büyük bir lütuftur. Fakat insanların çoğu bunun şükrünü eda etmez. Yani asıl mesele, ikinci bir fırsat tanınmasına rağmen şükürsüzlüktür.",
         "Bu kıssa, ahirette dirilişin imkânına da işaret eder. Allah bir toplulukla dünyada bu hâli yaşatarak, ölümden sonra dirilişin zor olmadığını gösterir. Nitekim aynı sûrenin devamında Hz. İbrahim'in kuşları, yüz yıl uyutulan zat ve diğer kıssalar da aynı mesajı verir.",
         "Özetle, ayetin bildirdiği; ölümden kaçmanın boşuna olduğu, hayat ve ölümün Allah'ın elinde olduğu, O'nun lütfunun geniş olduğu ve buna karşı şükürle yaşamak gerektiğidir. Ayrıntıları bilmemek ibreti eksiltmez.",
     ],
     "dersler": ["Ölümden kaçış yoktur; hayat da ölüm de Allah'ın elindedir.", "Korku insanı görevinden ve yurdundan uzaklaştırmamalıdır.", "Allah'ın verdiği ikinci fırsatlar büyük lütuftur; şükretmek gerekir.", "Dirilişin imkânı Allah'ın kudretiyle sabittir.", "Kur'an'ın bildirmediği ayrıntıların peşine düşmeden ibret almak esastır."]},
    {"id": "tur", "tur": "sure", "emoji": "⛰️", "ad": "Hz. Mûsâ'nın Tûr'da Allah ile Konuşması", "kaynak": "Tâhâ, 9-36; Neml, 7-12; Kasas, 29-35; A'râf, 142-145",
     "ozet": [
         "Hz. Mûsâ, Medyen'de yıllarca kaldıktan sonra ailesiyle birlikte Mısır'a doğru yola çıktı. Kasas sûresi, bu yolculuğun belirli bir süreyi tamamladıktan sonra olduğunu bildirir. Yolculuk sırasında geceleyin Tûr tarafında bir ateş gördü. Ailesine, burada durun, ben bir ateş gördüm, belki ondan size bir kor getiririm veya ateşin başında bir yol gösterici bulurum, dedi.",
         "Ateşe yaklaşınca ona seslenildi. Tâhâ sûresine göre ilk söz mealen şuydu: Ben senin Rabbinim, ayakkabılarını çıkar, çünkü sen kutsal vadi Tuvâ'dasın. Ben seni seçtim, şimdi vahyolunanı dinle. Gerçekten ben Allah'ım, benden başka ilah yoktur; bana ibadet et ve beni anmak için namaz kıl. Kasas sûresinde bu sesin, vadinin sağ yanındaki mübarek yerde, bir ağaçtan geldiği belirtilir.",
         "Bu anda Mûsâ'ya peygamberlik verildi. Kıyamet saatinin mutlaka geleceği, herkesin yaptığının karşılığını göreceği ve inanmayanın onu yoldan çıkarmaması gerektiği de bu seslenişte yer alır. Tevhid, namaz ve ahiret inancı, Mûsâ'ya bildirilen ilk esaslar olarak öne çıkar.",
         "Sonra Allah ona sağ elindeki şeyi sordu: Sağ elindeki nedir ey Mûsâ? O, bu benim asamdır, ona dayanırım, onunla koyunlarıma yaprak silkerim, onda benim için başka faydalar da vardır, dedi. Allah asayı yere atmasını söyledi. Mûsâ attı ve asa hareket eden bir yılan oldu. Mûsâ korkup geri döndü. Allah ona, tut onu ve korkma, biz onu ilk haline döndüreceğiz, dedi.",
         "Sonra elini koltuğunun altına sokmasını söyledi. Eli, bir kusur olmaksızın bembeyaz çıktı. Bunlar Mûsâ'ya verilen ilk mucizelerdi. Allah, Firavun'a gitmesini emretti, çünkü o azmıştı. Mûsâ ise bunun ağırlığını hissetti. Mealen şöyle dua etti: Rabbim, göğsümü genişlet, işimi kolaylaştır, dilimdeki düğümü çöz ki sözümü anlasınlar. Ailemden bana bir yardımcı ver, kardeşim Hârûn'u. Onunla gücümü pekiştir, onu işimde ortak kıl.",
         "Allah, istediklerini sana verdik, ey Mûsâ, buyurdu. Hârûn'un da peygamberlikte ona yardımcı kılınması kabul edildi. Kur'an bu duada, peygamberin bile kendi acizliğini Allah'a arz edip yardım dilediğini gösterir. Görev ağır olabilir, ancak Allah'tan yardım isteyenin yükü hafifler.",
         "Mûsâ'nın Allah ile konuşması, Kur'an'da özel bir ifade ile bildirilir. Nisâ sûresinde, Allah Mûsâ ile gerçekten konuştu, buyrulur. Bu sebeple Mûsâ'ya Kelîmullah, yani Allah ile konuşan lakabı verilmiştir. Bu konuşmanın keyfiyeti hakkında Kur'an ayrıntı vermez; bizim bilmemiz gereken, Allah'ın ona vahiy ve doğrudan hitapla seslendiğidir.",
         "Daha sonra, İsrailoğulları Mısır'dan kurtarıldıktan sonra, Allah Mûsâ ile kırk gecelik bir buluşma vakti belirledi. A'râf sûresine göre otuz gece olarak başlayan süre, on gece ile tamamlandı. Mûsâ gitmeden önce Hârûn'u kavmin başında bıraktı ve onlara düzeni sağlamasını, bozguncuların yolunu izlememesini söyledi.",
         "Mûsâ belirlenen vakitte geldiğinde Rabbi onunla konuştu. O, Rabbim bana kendini göster, sana bakayım, dedi. Allah, beni göremezsin, fakat dağa bak, yerinde durursa sen de beni görürsün, buyurdu. Rabbi dağa tecelli edince dağ paramparça oldu, Mûsâ da bayılıp düştü. Kendine gelince, seni tenzih ederim, sana tövbe ettim, ben inananların ilkiyim, dedi.",
         "Allah ona, ben seni peygamberliklerimle ve konuşmamla insanlar üzerine seçtim, verdiğimi al ve şükredenlerden ol, buyurdu. Ona levhalar yazıldı; bunlarda öğüt ve her şeyin açıklaması vardı. Bu kıssa, peygamberin acizliğini, Allah'ın büyüklüğünü ve vahyin değerini gösterir.",
     ],
     "dersler": ["Peygamber bile görevinin ağırlığını Allah'a arz edip yardım diler.", "Kutsal bir yere girerken edep ve saygı gösterilir.", "Mucizeler Allah'ın kudretini gösterir; insan korksa da Allah güven verir.", "Hayırlı işte yardımcı edinmek ve istişare etmek sünnettir.", "Allah'ın zatı dünyada görülmez; kul acizliğini bilip tövbe ve şükürle yaşar."]},
    {"id": "lutesi", "tur": "sure", "emoji": "🥀", "ad": "Hz. Nûh ve Hz. Lût'un Eşleri", "kaynak": "Tahrîm, 10-12",
     "ozet": [
         "Tahrîm sûresinin sonunda Allah Teâlâ, inkâr edenlere bir misal verir. Bu misalde iki kadın vardır: Nûh'un karısı ve Lût'un karısı. Ayet mealen şöyle der: Allah, inkâr edenlere Nûh'un karısıyla Lût'un karısını örnek verdi. Bu ikisi, kullarımızdan iki salih kulun nikâhı altındaydılar; onlara ihanet ettiler. Bu yüzden o iki peygamber, Allah'tan gelen hiçbir şeyi onlardan savamadı. Onlara, ateşe girenlerle birlikte siz de girin, denildi.",
         "Bu ayetten anlaşılan, bu iki kadının iman etmediği ve peygamber eşleri olmalarına rağmen kurtulamadıklarıdır. Kur'an, onların ihanetinin ne olduğunu ayrıntılı anlatmaz. Müfessirler bu ihaneti, namus anlamında değil, dinî konuda ihanet olarak yorumlamıştır. Nitekim İbn Abbas'ın bu yönde bir görüş bildirdiği kaynaklarda geçer. Zira peygamber eşlerinin iffetsizliği, Kur'an'ın anlayışına uygun düşmez.",
         "Rivayetlere göre Nûh'un karısı, kocasının deli olduğunu söylerdi, Lût'un karısı ise misafirlerin geldiğini kavmine haber verirdi. Bunlar tefsir kitaplarında geçen rivayetlerdir; Kur'an'da bu ayrıntılar yer almaz. Bu sebeple, kesin bilgi gibi aktarılmamalıdır, rivayete göre denmelidir.",
         "Hz. Nûh'un tufan kıssasında, oğlunun da imandan uzak kalarak kurtulanlar arasında yer alamadığı Hûd sûresinde anlatılır. Nûh, oğlu için dua ettiğinde, Allah ona, o senin ailenden değildir, çünkü onun yaptığı salih bir amel değildir, buyurdu. Bu ayetler, hidayetin soy veya akrabalıkla değil, iman ve amelle ilgili olduğunu açıkça gösterir.",
         "Hz. Lût'un kıssasında da benzer bir durum vardır. Allah, Lût'u ve ailesini kurtardı, ancak karısı, azapta kalanlardan oldu. A'râf sûresi bunu mealen şöyle bildirir: Onu ve ailesini kurtardık, yalnız karısı müstesna; o geride kalanlardan oldu. Hûd sûresinde de elçilerin Lût'a, yalnız karın hariç ailenle birlikte gece yola çık, dediği geçer.",
         "Aynı ayet grubunda ikinci bir misal daha verilir ve bu misal inananlar içindir. Allah, inananlara Firavun'un karısını örnek verdi. O, Rabbim, katında bana cennette bir ev yap, beni Firavun'dan ve onun yaptığından kurtar, beni zalim kavimden kurtar, diye dua etmişti. Böylece, kötü bir ortamda yaşayan kimsenin imanını koruyabileceği ve iyi bir ortamda yaşayanın da inkâr edebileceği gösterilir.",
         "Bu misalin sonunda Meryem'den de bahsedilir. Meryem, ırzını korudu, Allah ona ruhundan üfledi, o Rabbinin sözlerini ve kitaplarını tasdik etti ve gönülden itaat edenlerden oldu. Bu da, kadınların imanı ve takvası bakımından Allah katında değerli olabileceklerini gösterir. İman ve salih amel, cinsiyete bağlı değildir.",
         "Dört kadının hikâyesi birlikte düşünüldüğünde, Kur'an'ın şu mesajı ortaya çıkar. Peygamberle evlilik, tek başına kurtuluş sağlamaz; hidayet, kişinin kendi tercihidir. Aynı şekilde, Firavun gibi zalim bir adamla evli olmak, kişinin imanına engel olmaz. Her insan kendi iradesiyle sorumludur.",
         "Bu ayetlerin, Peygamberimizin hanımlarının bulunduğu sûrede yer alması da dikkat çekicidir. Sûrenin başındaki ayetlerde Peygamber hanımlarına bir uyarı vardır. Dolayısıyla, bu misaller, peygamber evinin hanımlarına, yakınlığın tek başına yeterli olmadığını hatırlatmaktadır. Bu da dinin esasının amel ve samimiyet olduğunu gösterir.",
         "Netice itibarıyla bu kıssa, Allah katında asıl ölçünün iman ve ihlas olduğunu bildirir. Ayetlerde geçen ayrıntıların ötesindeki rivayetler kesin değildir. Önemli olan, ayetin verdiği ilkeyi kavramaktır.",
     ],
     "dersler": ["Kurtuluş akrabalıkla değil, iman ve salih amelle gerçekleşir.", "Peygamberin eşi olmak bile imansızlığı kurtarmaz.", "Kötü bir ortamda yaşayan kişi, imanını koruyabilir; Firavun'un karısı buna örnektir.", "Her insan kendi tercihinden sorumludur.", "Kur'an'ın açıkça bildirmediği ayrıntılar rivayet olarak ele alınmalı, kesin bilgi gibi sunulmamalıdır."]},
    {"id": "dogum", "tur": "dini", "emoji": "🌟", "ad": "Peygamberimizin Doğumu ve Çocukluğu", "kaynak": "Siyer (İbn İshak, İbn Sa'd); Fîl sûresi; Duhâ, 6-8",
     "ozet": [
         "Peygamberimiz (s.a.v.), Fil Vakası yılı olarak bilinen yılda, Rebîülevvel ayında Mekke'de dünyaya geldi. Rivayetlerin çoğu, doğumunun bir pazartesi günü olduğunu bildirir; Müslim'deki bir hadiste, pazartesi günü oruç tutmayı sorulduğunda, o gün ben doğdum, buyurduğu aktarılır. Aynı yıl, Yemen valisi Ebrehe'nin Kâbe'yi yıkmak için fillerle geldiği, Fîl sûresinde anlatılan olay yaşandı.",
         "Babası Abdullah, Peygamberimiz doğmadan önce, Medine'ye yaptığı bir ticaret yolculuğunda vefat etmişti. Annesi Âmine, Vehb'in kızıydı. Dedesi Abdülmuttalib, Mekke'nin saygın ileri gelenlerindendi. Küçük çocuğa dedesi Muhammed adını verdi; bu isim Araplar arasında pek yaygın değildi. Annesi ise rivayete göre ona Ahmed adını da verdi.",
         "O dönemde Mekke eşrafı arasında çocukları sütanneye vermek yaygın bir âdetti. Bu, çocukların çölde sağlıklı büyümesi ve fasih Arapça öğrenmesi için yapılırdı. Peygamberimiz de Benî Sa'd kabilesinden Halîme adlı bir kadına verildi. Siyer kaynaklarına göre, Halîme başlangıçta yetim bir çocuğu almak istemese de sonunda onu aldı, ailesinin o yıl bereketle karşılandığı anlatılır. Bu ayrıntılar siyer rivayetleridir.",
         "Peygamberimiz yaklaşık iki yaşına kadar Halîme'nin yanında kaldı, sonra annesine getirildi. Ancak annesi, Mekke'deki salgından korktuğu için onu tekrar Halîme'ye gönderdi. Böylece Peygamberimiz, birkaç yıl daha Benî Sa'd'da kaldı. Burada hem Arapçayı fasih öğrendi, hem de sağlam bir bünye kazandı. Halîme'nin oğulları ve kızıyla süt kardeşlik bağı kuruldu.",
         "Bu dönemde meydana geldiği rivayet edilen göğsün yarılması olayı, Müslim'in rivayet ettiği bir hadiste anlatılır. Cebrâil geldi, Peygamberimizi yatırdı, kalbini çıkardı ve içinden bir parça aldı. Bu şeytanın senden payıdır, dedi, sonra kalbi zemzemle yıkadı ve yerine koydu. Çocuklar süt annesine koşup, Muhammed öldürüldü, dediler. Gittiklerinde rengi değişmiş buldular. Bu hadise sonrası Halîme endişelendi ve Peygamberimizi annesine teslim etti.",
         "Yaklaşık altı yaşında annesi Âmine, onu Medine'ye, babasının kabrini ve dayılarını ziyarete götürdü. Dönüş yolunda Ebvâ denilen yerde hastalanıp vefat etti. Peygamberimiz, böylece annesini de kaybetti. Cariyesi Ümmü Eymen onu Mekke'ye getirdi. Peygamberimiz, ileride Ebvâ'dan geçerken annesinin kabrini ziyaret ettiğini, Müslim ve diğer hadis kaynakları aktarır.",
         "Annesinden sonra dedesi Abdülmuttalib onu yanına aldı ve ona büyük şefkat gösterdi. Ancak iki yıl kadar sonra, Abdülmuttalib de vefat etti. Dedesi ölmeden önce, torununun bakımını oğlu Ebû Tâlib'e emanet etti. Ebû Tâlib, Peygamberimizi yetiştirdi; ona hem amcalık hem de babalık yaptı. Peygamberimiz, daha sonra da onun için şefkat ve minnet duygularını taşıdı.",
         "Çocukluğunda koyun güttüğü, Buhârî'deki bir hadiste anlatılır. Peygamberimiz, her peygamber koyun gütmüştür, buyurdu ve kendisinin de Mekkelilere ait koyunları birkaç kırat karşılığında güttüğünü söyledi. Ayrıca on iki yaşlarında amcası Ebû Tâlib ile birlikte Şam'a yaptığı ticaret yolculuğunda Busrâ'da Bahîrâ adlı bir rahiple karşılaştığı siyerde yer alır; bu olay ayrıntılarıyla rivayet farklılıkları taşır.",
         "Duhâ sûresi, Peygamberimizin çocukluk günlerine şu hatırlatmayla işaret eder: Seni yetim bulup barındırmadı mı? Seni yol bulmaz iken doğru yola iletmedi mi? Seni yoksul bulup zengin etmedi mi? Bu ayetler, yetimlikten ve yoksulluktan peygamberliğe uzanan hayatı Allah'ın himayesi altında anlatır. Peygamberimiz sonradan yetimlere özel bir önem vermiş, yetimi koruyanla cennette yan yana olacaklarını müjdelemiştir.",
         "Bu hayat, yetim bir çocuğun Allah'ın korumasıyla nasıl büyüyüp insanlığa rahmet olacağını gösterir. Anne baba şefkatinden erken yoksun kalan Peygamberimiz, ömrü boyunca yetimlere, yoksullara ve zayıflara karşı çok hassas olmuştur.",
     ],
     "dersler": ["Allah, yetimi korur ve onun için hayırlı sebepler yaratır.", "Büyük şahsiyetler çoğu zaman zor şartlarda yetişir.", "Yetimlere şefkat ve onları korumak Peygamberimizin sünnetidir.", "Çalışmak ve geçimini kazanmak, peygamberlerin de yolu olmuştur.", "Tarihî rivayetler değerlendirilirken sahih ve kesin bilgi, rivayetten ayrı tutulmalıdır."]},
    {"id": "abdulmuttalib", "tur": "dini", "emoji": "💧", "ad": "Abdülmuttalib ve Zemzem'in Yeniden Bulunması", "kaynak": "Siyer (İbn İshak, İbn Hişâm); Buhârî, Enbiyâ 9 (Zemzem'in kaynağı)",
     "ozet": [
         "Zemzem'in hikâyesi, Peygamberimiz'in dedesinden çok önce, Hz. İbrâhim döneminde başlar. Buhârî'deki rivayete göre Hz. İbrâhim, eşi Hz. Hâcer'i ve henüz bebek olan oğlu Hz. İsmâil'i Allah'ın emriyle ıssız Mekke vadisine bırakmış, yanlarına yalnızca biraz hurma ve su koymuştu. Bu azık tükenince Hz. Hâcer, evlâdına su bulmak için Safâ ile Merve tepeleri arasında yedi kez gidip geldi. Sonunda Cebrâil (a.s.) geldi ve yere vurdu; Hz. İsmâil'in ayağının dibinden su fışkırdı. Hz. Hâcer suyun etrafını toprakla çevirmeye başladı. Peygamberimiz (s.a.v.) bu olay için \"Allah İsmâil'in annesine rahmet etsin; Zemzem'i kendi hâline bıraksaydı, akan bir pınar olurdu\" buyurmuştur.",
         "Bu su sayesinde bölgeye kuşlar uğradı, kervanlar yerleşti. Yemen'den gelen Cürhüm kabilesi Hz. Hâcer'in izniyle Mekke'ye yerleşti. Hz. İsmâil onların arasında büyüdü, Arapçayı onlardan öğrendi ve aralarından evlendi. Hz. İbrâhim ile Hz. İsmâil daha sonra Kâbe'yi yeniden yükselttiler; Bakara sûresinde bu dua mealen anlatılır: \"Rabbimiz, bizden kabul buyur. Şüphesiz sen işitirsin, bilirsin.\"",
         "Yıllar geçti, Cürhüm kabilesi Mekke'de zulme ve Kâbe'ye saygısızlığa saptı. Siyer kaynaklarındaki rivayete göre başka kabilelerin baskısıyla şehri terk etmek zorunda kaldıklarında, Zemzem kuyusunu toprakla doldurup izini kaybettirdiler. Böylece Mekke'nin ana su kaynağı nesiller boyunca unutuldu, yeri kimse bilmez oldu. Bunu İbn İshak ve İbn Hişâm gibi siyer yazarları aktarır; ayrıntılarda bazı farklı anlatımlar vardır.",
         "Aradan uzun zaman geçti. Peygamberimiz'in dedesi Abdülmuttalib, Haşim'in oğluydu; asıl adı Şeybe idi. Mekke'de Kureyş'in saygın ve sözü dinlenen büyüğü olmuştu. Hacılara su ve yemek ikram etme (sikâye ve rifâde) görevi ondaydı. Zemzem kapalı olduğundan hacılara su, Mekke'nin çevresindeki kuyulardan taşınarak sunuluyor, bu da büyük bir zahmet gerektiriyordu.",
         "İbn İshak'ın aktardığına göre Abdülmuttalib Hicr'de, yani Kâbe'nin yanında uyurken rüyasında kendisine \"Tayyibe'yi kaz\" denildi. Ertesi gün \"Tayyibe nedir?\" diye sordu, cevap alamadı. Sonraki günlerde rüya tekrarladı; bu kez \"Berre'yi kaz\", sonra \"Mednûne'yi kaz\" denildi. Sonunda \"Zemzem'i kaz\" emri geldi. Rüyada yerin işareti de tarif edildi: Kan ve tezek arasında, karganın eşelendiği ve karınca yuvasının bulunduğu yerde, İsâf ve Nâile putlarının kurban kesildiği yerin yanında. Bu ayrıntılar sahih hadis kitaplarında değil, siyer rivayetlerinde geçer.",
         "Abdülmuttalib işaret edilen yeri bulup kazmaya başladığında, o sırada yalnızca bir oğlu vardı: Hâris. Kazmak için ona yardım etti. Kureyşliler kazının putların bulunduğu yerde yapıldığını görünce itiraz ettiler ve \"Bu bizim de atamızın kuyusu, bize de pay ver\" dediler. Abdülmuttalib bunu reddetti, çünkü bu işin kendisine özel olarak emredildiğini söylüyordu. Üç günlük kazının sonunda kuyunun taş örtüsü göründü ve Abdülmuttalib sevinçle tekbir getirdi. Kureyş bunun gerçekten İsmâil'in kuyusu olduğunu anladı.",
         "Rivayete göre kazı sırasında Cürhümlülerin gömdüğü altın geyik figürleri, kılıçlar ve zırhlar da çıktı. Kureyşliler bunlardan pay istedi; Abdülmuttalib kura çekmeyi önerdi. Kura sonucu kılıçlar ve geyikler Kâbe'ye ait çıktı, Abdülmuttalib'e ise kendi payı düştü. Abdülmuttalib kılıçlardan Kâbe kapısına kapı yaptırdı ve geyikleri oraya yerleştirdi; bu da rivayet kaynaklarında zikredilen ayrıntılardandır.",
         "Bu kazı Abdülmuttalib'in hayatında dönüm noktası oldu. Zemzem'i yeniden akıtınca hacılara su sunma görevi kolaylaştı ve ailesinin Mekke'deki itibarı daha da arttı. Tek oğlu olduğu için kazıda yalnız kaldığını düşünen Abdülmuttalib, Allah'tan çok sayıda oğul vermesini diledi ve rivayete göre on oğlu olur da büyüdüklerini görürse birini Allah için kurban edeceğine söz verdi. Bu adak, daha sonra oğlu Abdullah, yani Peygamberimiz'in babası ile ilgili meşhur olayın zeminini oluşturur.",
         "Zemzem, o günden bugüne hiç kesilmeden akmaktadır. Peygamberimiz (s.a.v.) Zemzem için \"Zemzem, kendisi için içilen şeye şifadır\" buyurmuştur (İbn Mâce, Ahmed; hadis âlimlerince sahih/hasen kabul edilir). Bir başka sahih rivayette ise Ebû Zer'e Zemzem hakkında \"O mübarek bir sudur, doyurucu bir yiyecektir\" buyurmuştur (Müslim). Hac ve umre sırasında Zemzem içmek, bu uzun hikâyenin bugüne uzanan devamıdır.",
         "Zemzem'in hikâyesi bize şunu öğretir: Allah'a tevekkül eden ve gayret gösteren kula yardımı kesilmez. Hz. Hâcer koşarak aradı, su Allah'ın lütfuyla çıktı. Abdülmuttalib de rüyada gelen işareti takip etti, kazdı ve ihmal edilen bereketi yeniden insanlara kazandırdı.",
     ],
     "dersler": ["Tevekkül, çalışıp gayret etmekle birlikte sonucu Allah'tan beklemektir.", "Unutulan hayırlı değerleri yeniden canlandırmak büyük bir iyiliktir.", "Hacılara ve misafirlere ikram etmek toplumda itibar kazandıran güzel bir hizmettir.", "Zemzem, Hz. Hâcer'in sabrının ve Allah'ın rahmetinin devam eden delilidir.", "Siyer rivayetlerini sahih hadislerden ayırarak ve temkinli aktarmak gerekir."]},
    {"id": "fatima", "tur": "dini", "emoji": "🌸", "ad": "Hz. Fâtıma", "kaynak": "Buhârî, Fezâilü'l-Ashâb ve Nafakât; Müslim, Fezâilü's-Sahâbe; Ebû Dâvûd, Edeb; siyer",
     "ozet": [
         "Hz. Fâtıma, Peygamberimiz (s.a.v.) ile Hz. Hatîce'nin en küçük kızıdır. Hz. Hatîce'nin Peygamberimiz'e her koşulda destek olduğu yıllarda yetişti; Mekke'de müşriklerin baskısını, boykotu ve ailesinin zorlu günlerini gördü. Onun doğum yılı konusunda kaynaklarda farklı rivayetler vardır; önemli olan, küçük yaşta annesini kaybettikten sonra babasının yanında büyüyüp onun en yakın yardımcılarından biri olmasıdır.",
         "Peygamberimiz Fâtıma'ya çok değer verirdi. Buhârî ve Müslim'deki hadiste şöyle buyurur: \"Fâtıma benden bir parçadır. Kim onu üzerse beni üzmüş olur.\" Hz. Âişe de Ebû Dâvûd ve Tirmizî'de geçen rivayetinde şunu anlatır: \"Konuşmada ve tavırda Fâtıma kadar Allah Resûlü'ne benzeyen kimseyi görmedim. O, Peygamberimiz'in yanına geldiğinde Peygamberimiz ayağa kalkar, onu öper ve yerine oturturdu; Peygamberimiz onun yanına gittiğinde de o kalkar, babasını öper ve yerine oturturdu.\"",
         "Hz. Fâtıma Medine'de Hz. Ali ile evlendi; evlilik genellikle hicretin ikinci yılında gösterilir. Rivayetlere göre mehir ve ev eşyası çok sadeydi. Bu sade başlangıç, Peygamberimiz'in kızlarına dünya malından çok güzel ahlâk ve kanaat öğrettiğini gösterir. Hasan, Hüseyin, Zeynep ve Ümmü Gülsüm bu evliliğin çocukları olarak bilinir.",
         "Evlerindeki günlük hayat zordu. Hz. Ali'nin Buhârî ve Müslim'de geçen anlatımına göre Hz. Fâtıma el değirmeni çevirmekten ellerinde yara olmuş, su taşımaktan göğsünde iz kalmıştı. Bir gün Peygamberimiz'e savaştan gelen esirlerden hizmetçi isteyip rahatlamak için babasının evine gitti. Peygamberimiz evde bulunmayınca, Hz. Âişe'ye durumu söyleyip döndü. Peygamberimiz akşam eve gelince bu durumu öğrendi ve onların evine gitti.",
         "Hz. Ali anlatır: Biz yatağımıza girmiştik. Peygamberimiz geldi, kalkmak istedik; \"Yerinizde kalın\" buyurdu ve aramıza oturdu. Sonra \"İstediğinizden daha hayırlısını size öğreteyim mi?\" dedi ve şöyle buyurdu: Yatağa girince otuz üç kez sübhanallah, otuz üç kez elhamdülillah, otuz dört kez Allahu ekber deyin. Bu, hizmetçiden daha hayırlıdır. Hz. Ali, o günden sonra bu zikri hiç bırakmadığını söyler. Namaz sonrası ve yatak tesbihatının güzel bir örneği olan bu hadise, Hz. Fâtıma'nın zorluğa sabrını ve Peygamberimiz'in ona öğrettiği dünya-ahiret dengesini gösterir.",
         "Hz. Fâtıma'nın faziletine dair hadisler çoktur. Peygamberimiz, \"Fâtıma cennet ehli kadınların hanımefendisidir\" buyurmuştur (Buhârî, Tirmizî ve diğer hadis kitaplarında geçen rivayetlerde, ifadelerde küçük farklar vardır). Müslim'de ve Tirmizî'de aktarılan bir hadiste ise Peygamberimiz, Hasan ve Hüseyin ile Hz. Ali ve Fâtıma'yı bir örtünün altına alıp Ahzâb sûresindeki ayeti okur: \"Allah, ey Ehl-i Beyt, sizden kiri gidermek ve sizi tamamen temizlemek ister.\" Böylece Ehl-i Beyt sevgisi ve saygısı ümmetin vazifesi olarak bildirilmiştir.",
         "Peygamberimiz'in vefatına yakın bir dönemde yaşanan olay Buhârî ve Müslim'de Hz. Âişe'den şöyle anlatılır: Peygamberimiz Fâtıma'yı yanına çağırdı ve kulağına bir şey fısıldadı; Fâtıma ağladı. Sonra bir daha fısıldadı; bu kez güldü. Hz. Âişe sebebini sorduğunda Hz. Fâtıma önce söylemedi. Peygamberimiz vefat edince anlattı: Birinci sefer bu hastalıktan vefat edeceğini haber vermiş, ağlamıştı. İkinci sefer ise ailesinden kendisine ilk kavuşacak kişinin Fâtıma olduğunu ve cennet kadınlarının efendisi olacağını bildirmiş, bu yüzden gülmüştü.",
         "Hz. Fâtıma, Peygamberimiz'in vefatından sonra uzun yaşamadı. Buhârî ve Müslim'de Hz. Âişe'den gelen rivayete göre babasından yaklaşık altı ay sonra vefat etti. Bu dönemde yaşanan bazı mirasla ilgili görüşmeler kaynaklarda anlatılır; konuyla ilgili yorumlar farklı olsa da Hz. Fâtıma'nın Peygamberimiz'e olan bağlılığı ve ona duyduğu özlem açıktır.",
         "Hz. Fâtıma'nın hayatı, dünyanın sadeliğine sabreden, babasına vefalı, eşine destek olan bir kadının örneğidir. Peygamber kızı olmak ona ayrıcalık getirmiş, ancak o bunu zahmetsiz bir hayat için değil; ibadet, sabır ve ahlâk için bir sorumluluk olarak yaşamıştır. Bugün her gece Hz. Fâtıma tesbihatı olarak bilinen otuz üç, otuz üç, otuz dört zikri yapan müminler, bu evin zorluk içindeki bereketini hatırlar.",
     ],
     "dersler": ["Peygamber ailesine sevgi, onların örnek ahlâkını yaşamakla gösterilir.", "Sabır ve kanaat, zor şartları nimete çevirir.", "Yatakta okunan tesbihat, dünyevî bir ihtiyacın yerine ahiret kazancı kazandırır.", "Babaya saygı ve sevgi, Fâtıma'nın ahlâkında güzel bir örnektir.", "Faziletli kimselerin hayatı, onlara abartı katmadan sahih kaynaklardan öğrenilmelidir."]},
    {"id": "aise", "tur": "dini", "emoji": "📚", "ad": "Hz. Âişe", "kaynak": "Buhârî, Şehâdât 15 ve Megâzî 34 (İfk); Müslim, Tevbe 56; Nûr, 11-26; Tirmizî; siyer",
     "ozet": [
         "Hz. Âişe, Hz. Ebû Bekir'in kızı ve Peygamberimiz'in (s.a.v.) hanımlarındandır. Hz. Hatîce'nin vefatından sonra Peygamberimiz'le nikâhlandı. Buhârî'deki rivayete göre nikâh Mekke'de kıyıldı, evlilik hayatı ise Medine'de başladı. Peygamber evinde yetişerek ilim, edep ve hafıza bakımından ümmetin en önemli kadın âlimlerinden biri oldu.",
         "Peygamberimiz Hz. Âişe'yi severdi ve bunu saklamadı. Buhârî ve Müslim'de Amr b. Âs'ın anlatımına göre \"İnsanlar içinde en çok kimi seviyorsun?\" diye sorulduğunda \"Âişe'yi\" buyurdu. Erkeklerden kimi sorulunca da \"Babasını\" cevabını verdi. Başka bir hadiste \"Âişe'nin diğer kadınlara üstünlüğü, serîdin diğer yemeklere üstünlüğü gibidir\" buyurdu (Buhârî, Müslim).",
         "Hz. Âişe'nin hayatının önemli olaylarından biri, teyemmüm ayetinin gelmesine vesile olan gerdanlık hadisesidir. Buhârî'de anlatıldığına göre bir seferde Hz. Âişe'nin gerdanlığı kaybolmuş, Peygamberimiz ve sahabe onu aramak için durmuşlardı. Yanlarında su yoktu ve vakit namaz vaktine gelmişti. Sahabe bu sebeple Hz. Ebû Bekir'e sitem etti; Hz. Ebû Bekir de kızını azarladı. Sonra teyemmüm ayeti indi. Usayd b. Hudayr: \"Ey Ebû Bekir ailesi, bu sizin ilk bereketiniz değil\" dedi.",
         "Hz. Âişe'nin en zorlu imtihanı İfk, yani iftira hadisesidir. Benî Mustalık dönüşünde konaklama yerinde ordudan geri kaldı; Safvân b. Muattal onu devesine bindirip orduya yetiştirdi. Münafıklar bu durumu iftiraya dönüştürdü ve Medine'de dedikodu yayıldı. Buhârî'deki uzun rivayette Hz. Âişe, hasta olduğu için bir ay boyunca olanlardan habersiz kaldığını, Peygamberimiz'in her zamanki şefkatli tavrını göremeyince şüphelendiğini anlatır.",
         "Bir ay süren bu dönem Hz. Âişe için çok ağır geçti. Peygamberimiz bu süre içinde Hz. Ali ve Üsâme gibi kişilere danıştı; Üsâme hayırdan başka bir şey bilmediğini söyledi. Hz. Âişe ise sabretti. Buhârî'de bu sırada Hz. Yakub'un sözü olan \"Artık bana düşen güzel bir sabırdır\" ifadesini hatırladığı geçer. Sonunda Peygamberimiz'e vahiy geldi ve Nûr sûresinin ilk on yedi kadar ayeti nazil olup Hz. Âişe'nin temize çıktığı bildirildi.",
         "Peygamberimiz sevinçle \"Müjde ey Âişe! Allah seni temize çıkardı\" dedi. Annesi, \"Kalk, Peygamberimiz'e git\" dediğinde Hz. Âişe \"Hayır, ona da gitmeyeceğim; yalnızca beni temize çıkaran Allah'a hamd ederim\" cevabını verdi. Nûr sûresi mealen \"Siz bunu kendiniz için bir şer sanmayın; bilakis o sizin için hayırdır\" der. Hz. Ebû Bekir, iftiraya karışan akrabası Mistah'a yaptığı yardımı kesmeye yeminli olmuştu; ayet \"Allah'ın sizi bağışlamasını istemez misiniz?\" diye sorunca yardımı yeniden başlattı.",
         "Hz. Âişe aynı zamanda ilim sahibiydi. Rivayet edilen hadis sayısı yaklaşık iki bin iki yüzdür ve sahabe arasında en çok hadis rivayet edenler arasındadır. Sahabe, anlaşmazlık yaşadıkları fıkıh ve hadis konularında ona danışırdı. Ebû Mûsâ el-Eş'arî'nin \"Biz sahabe bir mesele hakkında zorlandığımızda Âişe'ye sorardık, onda bu konuda ilim bulurduk\" dediği Tirmizî'de aktarılır. Hz. Âişe bazı sahabe görüşlerini düzeltmiş, Peygamberimiz'in ev içi hayatını ümmete aktarmıştır.",
         "Peygamberimiz'in son günlerinde de Hz. Âişe'nin odasında kalmak için diğer hanımlarından izin istediği Buhârî'de anlatılır. Peygamberimiz, Hz. Âişe'nin göğsüne ve boynuna yaslanmış hâldeyken vefat etti; bu yüzden Hz. Âişe, Allah'ın kendisine verdiği nimetlerden biri olarak bunu sayardı. Peygamberimiz onun odasında defnedildi.",
         "Hz. Âişe, Peygamberimiz'den sonra yaklaşık kırk beş yıl yaşadı, ilim ve ibadetle meşgul oldu, gelenlere ders verdi. Hicri 58 yılında Ramazan ayında vefat ettiği rivayet edilir; vasiyeti üzerine geceleyin Bakî Mezarlığı'na defnedildi, cenaze namazını Ebû Hüreyre kıldırdı. Onun hayatı, bir iftira karşısında sabır ve Allah'a güvenle durulabileceğini, ilmin ise bir kadını ümmetin hocası yapabileceğini gösterir.",
     ],
     "dersler": ["İftiraya karşı sabır ve Allah'a güven, hakikati ortaya çıkarır.", "Bilmediğimiz bir şey hakkında konuşmamak ve dedikoduya kulak vermemek gerekir.", "Kadın da ilimde ve ümmetin eğitiminde önemli bir yer tutabilir.", "Affetmek ve iyiliği sürdürmek, Ebû Bekir'in Mistah örneğinde olduğu gibi yüce bir ahlâktır.", "Peygamber evinin hayatı, ümmetin dinî ve ahlâkî yaşantısı için bir kaynaktır."]},
    {"id": "alicomert", "tur": "dini", "emoji": "🍞", "ad": "Hz. Ali ve Ailesinin Cömertliği", "kaynak": "İnsan, 5-12; Vâhidî, Zemahşerî gibi tefsirlerdeki rivayetler (hadis âlimlerince zayıf); Buhârî, Müslim, Ebû Dâvûd",
     "ozet": [
         "Bu hikâye, çok bilinen ama dikkatle aktarılması gereken bir anlatıdır. Bazı tefsirlerde, İnsan (Dehr) sûresinin 5-12. ayetlerinin Hz. Ali, Hz. Fâtıma ve çocukları hakkında indiği anlatılır. Ancak bu rivayet, hadis âlimlerince sağlam kabul edilmez; senedinde zayıflık bulunduğunu söyleyen birçok âlim vardır. Dolayısıyla aşağıdaki olay, \"rivayete göre\" diye aktarılabilir ama kesin tarihî bir olay olarak değil.",
         "Rivayetin özeti şöyledir: Hasan ve Hüseyin hastalanmış, Peygamberimiz ziyaretlerine gitmişti. Hz. Ali, Hz. Fâtıma ve hizmetçileri Fıdda şifa bulmaları hâlinde üç gün oruç tutmaya söz verdiler. Çocuklar iyileşti ve oruçlara başlandı. Evde yiyecek olarak sadece bir miktar arpa vardı; Hz. Ali bir kısmını borç aldı veya çalışarak elde etti, Hz. Fâtıma onu öğütüp ekmek yaptı.",
         "Rivayete göre birinci gün iftar vakti kapıya bir yoksul geldi ve yemek istedi. Aile yiyeceklerini ona verdi, kendileri sadece suyla iftar etti. İkinci gün bir yetim, üçüncü gün bir esir geldi; yine aynısı yapıldı. Sonunda Peygamberimiz onların ne kadar aç olduğunu görünce üzüldü ve bu sırada ilgili ayetlerin indiği anlatılır. Bu rivayet Vâhidî ve Zemahşerî gibi müfessirlerde yer alsa da, ravileri bakımından eleştirilmiş, bazı âlimler uydurma bile demiştir.",
         "Hadis ve tefsir âlimlerinin bu rivayete itirazının sebeplerinden biri şudur: İnsan sûresinin Mekkî olduğu görüşü yaygındır; Hasan ve Hüseyin ise Medine'de doğmuştur. Zaman bakımından tutarlı olmadığı için olay ayetin iniş sebebi sayılmayabilir. Yine de ayetlerin içeriği, Allah için yedirenlerin övüldüğünü açıkça belirtir ve bu anlam sahih kaynaklarla da desteklenir.",
         "Ayetler mealen şöyledir: Onlar, kendileri sevdikleri hâlde yemeği yoksula, yetime ve esire yedirirler ve \"Biz size ancak Allah rızası için yediriyoruz; sizden bir karşılık ya da teşekkür beklemiyoruz\" derler. \"Biz, asık suratlı ve çetin bir günde Rabbimiz'den korkarız\" derler. Allah da onları o günün şerrinden korur, yüzlerine parlaklık ve gönüllerine sevinç verir, sabretmelerine karşılık cennet ve ipek giysi ile mükâfatlandırır.",
         "Bu ayetler, rivayetin doğruluğundan bağımsız olarak, cömertliğin ölçüsünü verir: sevdiğin şeyden vermek, karşılık beklememek ve ihlâsla yapmak. Peygamberimiz de \"Hurmanın yarısıyla da olsa kendinizi ateşten koruyun\" buyurmuştur (Buhârî, Müslim). Cömertlik varlıkla değil niyet ve fedakârlıkla ölçülür.",
         "Sahih kaynaklarda Hz. Ali ve Hz. Fâtıma'nın sade hayatını gösteren olaylar vardır. Buhârî ve Müslim'de Hz. Ali'nin anlatımıyla, Fâtıma'nın el değirmeniyle uğraşıp elinin yarandığı, hizmetçi isteyince Peygamberimiz'in ona yatakta otuz üç sübhanallah, otuz üç elhamdülillah, otuz dört Allahu ekber öğrettiği bilinir. Bu hadise, ailenin yoksulluğuna sabrını ve Peygamberimiz'in onlara ahiret kazancını göstermesini aktarır.",
         "Ayrıca Ebû Dâvûd ve Nesâî'de geçen rivayetlere göre evlilik sırasında Hz. Ali'nin mehir olarak elindeki zırhı verdiği anlatılır. Hz. Ali'nin zühd ve sadeliği, Peygamberimiz'in \"Ben kimin mevlâsı isem Ali de onun mevlâsıdır\" hadisi (Tirmizî, Ahmed b. Hanbel) ve Hayber'de bayrağı ona vereceğini müjdelemesi (Buhârî, Müslim) gibi sahih rivayetlerle de gösterilir. Bunlar ondaki cesaret, ilim ve cömertliği ispat için yeterlidir.",
         "Netice olarak bu başlık altında iki şey ayrı tutulmalıdır: Zayıf rivayetle gelen üç günlük oruç ve yedirme anlatısı ve sahih kaynaklarda geçen ve ailenin sade hayatını gösteren olaylar. İlkini kesin bilgi gibi nakletmemek, ikincisini ise öğüt ve örnek olarak kullanmak doğrudur. Çünkü din bilgisi, sağlam kaynağa dayanmakla güvenilir olur.",
     ],
     "dersler": ["Zayıf rivayetleri kesin bilgi gibi aktarmamak, ilmî sorumluluktur.", "Ayetin verdiği ölçü: Allah rızası için, karşılık beklemeden yedirmek.", "Cömertlik, elinde çok olandan değil, sevdiğinden paylaşabilen kimseden beklenir.", "Ehl-i Beyt'in sabrı ve sadeliği, sahih rivayetlerle de örnek alınabilir.", "Yoksula, yetime ve esire iyilik, Kur'an'ın tekrar tekrar vurguladığı bir değerdir."]},
    {"id": "esma", "tur": "dini", "emoji": "👜", "ad": "Esmâ bint Ebû Bekir ve Hicret Yemek Torbası", "kaynak": "Buhârî, Cihâd 76 ve Menâkıbü'l-Ensâr 45; Müslim, Zekât; İbn İshak, İbn Hişâm",
     "ozet": [
         "Hz. Esmâ, Hz. Ebû Bekir'in kızı ve Hz. Âişe'nin ana bir kardeşi değil, baba bir ablasıdır. İlk Müslümanlar arasında yer aldı. Mekke'de Müslümanların en sıkıntılı günlerini yaşadı ve hicret yolculuğunda Peygamberimiz (s.a.v.) ile babasına yardım etti. Bu yardım yüzünden \"Zâtü'n-Nitâkayn\", yani iki kuşak sahibi lakabıyla anıldı.",
         "Hicret hazırlığı sırasında Hz. Ebû Bekir ile Peygamberimiz Mekke'den ayrılacaktı. Buhârî'deki rivayete göre Hz. Âişe ve Hz. Esmâ, yolculuk için yiyecek hazırladılar. Yiyecek torbası ve su kabını bağlayacak ip bulunamadı. Hz. Esmâ kuşağını ikiye böldü; birini torbanın ağzını bağlamak, diğerini su kabı için kullandı. Peygamberimiz bu davranışı duyunca ona cennette iki kuşak müjdelediği söylenir; bu ayrıntı hadis kitaplarında ihtilaflı aktarılır, ama lakabı kuvvetle bilinir.",
         "Peygamberimiz ve Hz. Ebû Bekir Sevr Mağarası'na sığındılar. Esmâ her gün gizlice yiyecek götürdü, Mekke'de olup biteni Hz. Ebû Bekir'in oğlu Abdullah ise haber taşıdı. Kur'an bu dönemi mealen şöyle anlatır: \"Hani ikisi mağaradaydı; arkadaşına 'Üzülme, çünkü Allah bizimle beraberdir' diyordu\" (Tevbe 40). Esmâ, bu zor günlerde gençlik ve cesaretiyle yardımcı oldu.",
         "Peygamberimiz Mekke'den ayrıldığında müşrikler çok sinirlendi. İbn İshak'ın aktardığı rivayette Ebû Cehil, Hz. Esmâ'nın evine geldi ve \"Baban nerede?\" diye sordu. Hz. Esmâ \"Bilmiyorum\" deyince Ebû Cehil onun yüzüne şiddetle tokat attı; küpesi düştü. Bu sırada hamile olan Esmâ yılmadı ve sırrı vermedi. Bu rivayet siyer kaynaklarında yer alır.",
         "Hz. Ebû Bekir hicret ederken bütün parasını yanına almıştı. Babası Ebû Kuhâfe henüz Müslüman değildi ve gözleri görmüyordu. Evi ziyaret edip \"Görüyorum ki Ebû Bekir hem sizi parasız bıraktı, hem de kendisi gitti\" dedi. Hz. Esmâ, \"Hayır dede, bize çok şey bıraktı\" dedi. Aslında para yoktu; Esmâ bir kuytu yere taş koyup üzerine bez örttü ve dedesinin elini oraya koydurdu. Ebû Kuhâfe \"Mal bırakmışsa güzel\" dedi. Bu rivayet Ahmed b. Hanbel ve siyer kaynaklarında geçer; Hz. Esmâ'nın kendi anlatımına dayanır.",
         "Esmâ hicret ettiğinde hamileydi. Kubâ'ya vardığında oğlu Abdullah b. Zübeyr dünyaya geldi. Buhârî'de bildirildiğine göre, bu çocuk muhacirlerin Medine'de doğan ilk çocuğuydu. Müslümanlar bu sebeple çok sevindiler ve tekbir getirdiler; çünkü Yahudilerin \"Biz onları büyü yaptık, çocukları olmaz\" demesi yalanlanmış oldu.",
         "Hz. Esmâ'nın cömertliği ve ailesine bağlılığı çok bilinir. Buhârî ve Müslim'de anlatılana göre müşrik olan annesi Kuteyle ona hediye getirdiğinde Esmâ kabul etmekten çekindi ve Peygamberimiz'e sordu. Peygamberimiz \"Evet, annenle ilişkini sürdür\" buyurdu. Bu hadis, anne babaya saygının inanç farkıyla sınırlanmadığını gösterir. Ayrıca Kur'an'da Mümtehine 8. ayet, dinleri yüzünden savaşmayanlara iyilik etmeyi yasaklamaz.",
         "Medine'de eşi Zübeyr b. Avvâm'ın arazisinden hurma çekirdeklerini başında taşıdığı, evde at bakımını yaptığı Buhârî'de kendisinden aktarılır. Çok yoksuldu ama şikâyet etmedi. Peygamberimiz ona başkalarına cömert olmayı, saymadan vermeyi öğütledi; \"Sayma, yoksa Allah da sana sayarak verir\" buyurduğu rivayet edilir (Buhârî, Müslim).",
         "Hz. Esmâ uzun ömür sürdü ve yaklaşık yüz yaşında vefat etti. Oğlu Abdullah b. Zübeyr, Mekke'de Haccâc'ın kuşatması sırasında şehit edildiğinde de sabretti ve ağlamadan kabullendi. Onun hayatı, bir kuşağın bile Allah yolunda bir göreve dönüşebileceğini ve sıradan görünen yardımların tarihin akışını etkileyebileceğini gösterir.",
     ],
     "dersler": ["Küçük görünen bir yardım, büyük bir görevin parçası olabilir.", "Sırrı korumak ve tehdide rağmen doğruyu söylemeyi bırakmamak cesaret ister.", "Anne babaya iyilik, farklı inançta olsalar da devam eder.", "Yoksulluk içinde şikâyet etmeden çalışmak izzettir.", "Hz. Esmâ gibi kadınlar, İslâm'ın ilk yıllarındaki fedakârlıkta öncüdür."]},
    {"id": "cabir", "tur": "dini", "emoji": "🍲", "ad": "Câbir'in Hendek Yemeği", "kaynak": "Buhârî, Megâzî 29; Müslim, Eşribe 141; Ahzâb, 9-11",
     "ozet": [
         "Hendek Savaşı, hicretin beşinci yılında, Medine'nin etrafı müşrik ve Yahudi kabilelerin oluşturduğu büyük bir ordu tarafından kuşatılınca yaşandı. Peygamberimiz (s.a.v.) Selmân-ı Fârisî'nin tavsiyesiyle Medine'nin açık tarafına hendek kazılmasını istedi. Ahzâb sûresi bu zor günleri mealen şöyle anlatır: \"Hani onlar size hem üstünüzden hem altınızdan gelmişlerdi; gözler dönmüş, yürekler gırtlağa gelmişti.\"",
         "Hendek kazma işi soğuk bir mevsimde, çok sınırlı yiyecekle yürütüldü. Sahabe kendi elleriyle toprak kazdı ve kazılan toprağı sırtında taşıdı. Buhârî'de Enes'ten bildirildiğine göre onlar \"Biz Muhammed'e biat edenleriz, hayat boyunca cihad üzere\" diye şiirler okuyarak neşelenirdi; Peygamberimiz de \"Allah'ım, asıl hayat ahiret hayatıdır\" diyerek karşılık verirdi.",
         "Câbir b. Abdullah da bu günlerde hendek kazanlar arasındaydı. Anlattığına göre sahabe açlıktan karnına taş bağlamıştı; Peygamberimiz'in karnında ise iki taş vardı. Câbir bunu görünce çok üzüldü ve Peygamberimiz'den izin isteyip eve gitti. Hanımına \"Peygamberimiz'de dayanılmaz bir açlık gördüm; yanında yiyecek bir şey var mı?\" diye sordu.",
         "Hanımı bir torba çıkardı; içinde yaklaşık bir sâ' arpa vardı. Evde küçük bir de oğlak bulunuyordu. Câbir oğlağı kesti, hanımı arpayı öğüttü ve hamur yoğurdu. Et çömleğe kondu ve ocağa kuruldu. Hamur mayalanmak üzereyken Câbir Peygamberimiz'in yanına gitti ve \"Ey Allah'ın Resûlü, küçük bir yemeğimiz var; bir iki kişiyle gel\" dedi. Peygamberimiz \"Ne kadar yemek?\" diye sordu. Câbir söyleyince \"Bu çok ve güzel\" buyurdu ve ekledi: \"Hanımına söyle, ben gelmeden çömleği ocaktan almasın ve ekmeği fırından çıkarmasın.\"",
         "Sonra Peygamberimiz yüksek sesle \"Ey Hendek halkı! Câbir size yemek yapmış, hepiniz buyurun\" diye seslendi. Câbir \"İnnâ lillâh\" dedi; bin kadar insan geliyordu. Eve dönüp hanımına durumu anlattığında kadın \"Peygamberimiz sana yiyeceğin miktarını sordu mu?\" diye sordu. Câbir \"Evet\" deyince kadın \"O hâlde Allah ve Resûlü daha iyi bilir\" cevabını verdi. Câbir'in sıkıntısı bu cevapla dağıldı.",
         "Peygamberimiz geldi ve hamurun içine tükürüğünü bırakıp bereket duâ etti. Sonra çömleğe de aynısını yaptı. \"Bir ekmek yapıcı çağırın, seninle birlikte yapsın; çömleği de kapağını açmadan kepçeyle alın\" buyurdu. Sahabe on'ar on'ar yemeye oturdu. Câbir, \"Allah'a yemin olsun, hepsi yedi ve bıraktı. Çömleğimiz hâlâ kaynıyordu, hamurumuz da hâlâ ekmek olarak pişiyordu\" der.",
         "Müslim'de benzer bir rivayet de bulunur: Câbir'in babası Abdullah, Uhud'da şehit olmuş ve geride borç bırakmıştı. Bu hâl, Câbir'in ailesinin maddî olarak sıkıntılı olduğunu gösterir. Peygamberimiz'in onların küçücük bir yemeğini bile geniş bir sofraya çevirmesi, bu aileye gösterilen özel bir ihsandır.",
         "Hendek Savaşı sırasında bereket mucizesi yalnız bu olayla sınırlı değildi. Buhârî'de, kazılan yerde çıkan büyük bir kayayı Peygamberimiz'in vurmasıyla kum gibi dağıldığı ve her vuruşta Şam, Sana ve Medâyin'in fethinin müjdelendiği anlatılır. İbn Hişâm'ın siyerinde de bu müjdeler yer alır. Bu rivayetler imanı güçlendiren işaretlerdir.",
         "Savaşın sonunda Allah şiddetli bir fırtına gönderdi ve düşman ordusu dağıldı. Ahzâb sûresi mealen \"Ey iman edenler! Allah'ın size olan nimetini hatırlayın; size ordular gelmişti, biz de onların üzerine bir rüzgâr ve sizin görmediğiniz askerler gönderdik\" der. Câbir'in yemeği, Allah'ın en zor anda bile bereket verebileceğini gösteren küçük ama unutulmaz bir sahnedir.",
         "Bu hikâye bize paylaşmanın bereket getirdiğini öğretir. Câbir elindeki azıcık şeyi Peygamberimiz'e ikram etmek için hazırladı; Allah da onu bin kişiye yetecek hâle getirdi. Peygamberimiz de açlığı sahabeyle paylaşarak liderlik ve merhametin örneğini verdi.",
     ],
     "dersler": ["Az olanı paylaşmak, Allah'ın izniyle bereketlenir.", "Lider, zorluğu halkıyla birlikte çeker.", "Dua ve tevekkül, çalışmayla birlikte olunca sonuç verir.", "Câbir'in hanımı gibi sakin ve teslimiyetli olmak, sıkıntıyı hafifletir.", "Mucizeler Allah'ın Peygamberimiz'e verdiği delillerdir; onlara iman gerekir."]},
    {"id": "ummususeym", "tur": "dini", "emoji": "💍", "ad": "Ümmü Süleym ve Ebû Talha", "kaynak": "Nesâî, Nikâh 65; Müslim, Fezâil 107; Buhârî, Tefsîr (Âl-i İmrân 92); siyer",
     "ozet": [
         "Ümmü Süleym (Rumeysâ veya Gumeysâ bint Milhân), Medineli Hazrec kabilesinin Neccâroğulları koluna mensup bir hanımdı. İlk eşi Mâlik'ten Enes adında bir oğlu vardı. Medine'ye İslâm'ın ilk ulaştığı yıllarda, Mus'ab b. Umeyr'in tebliği sonrasında Müslüman oldu. Kocası Mâlik bu yeni dine tepki gösterip Şam tarafına gitti ve orada öldü. Ümmü Süleym ise küçük Enes'i hem Allah'a inanan hem de güzel ahlâklı biri olarak yetiştirmeye karar verdi.",
         "Bir süre sonra Medine'nin saygın isimlerinden Ebû Talha (Zeyd b. Sehl) ona evlenme teklif etti. Ebû Talha o sırada henüz müşrikti. Nesâî'nin Enes'ten aktardığı rivayete göre Ümmü Süleym ona şöyle cevap verdi: Senin gibi bir adamı geri çevirmem; ancak sen kâfirsin, ben ise Müslüman bir kadınım. Sizinle evlenmem bana helâl olmaz. Müslüman olursan, mehrim budur; senden başka bir şey istemem.",
         "Rivayete göre Ümmü Süleym, Ebû Talha'nın taptığı putun bir ağaçtan yontulduğunu hatırlatarak, kendi elleriyle yapılan bir şeye tapmanın yanlışlığını nazik bir dille ona gösterdi. Ebû Talha bir süre düşündü ve sonunda kelime-i şehâdet getirdi. Hadisi nakleden Sâbit el-Bunânî, Ümmü Süleym'in mehrinden daha değerli bir mehir duymadığını söylemiştir; çünkü mehri İslâm idi. Böylece Ebû Talha ile Ümmü Süleym evlendi.",
         "Ebû Talha, Müslüman olduktan sonra İslâm'ın en cömert ve cesur Ensâr'ından biri oldu. Medine'nin en değerli hurmalıklarına sahipti; en sevdiği mal ise Mescid-i Nebevî'nin karşısındaki Beyruhâ bahçesiydi. Peygamberimiz (s.a.v.) o bahçeye girer, suyundan içerdi. \"Sevdiğiniz şeylerden harcamadıkça iyiliğe erişemezsiniz\" mealindeki Âl-i İmrân 92. ayet inince Ebû Talha Resûlullah'a gelip bahçesini Allah yolunda vermek istediğini söyledi. Peygamberimiz (s.a.v.) bu kazancın kârlı olduğunu belirtti ve bahçeyi yakın akrabasına dağıtmasını tavsiye etti. Ebû Talha da bahçeyi akrabaları arasında paylaştırdı (Buhârî, Müslim).",
         "Ümmü Süleym'le Ebû Talha'nın evliliğinden bir oğulları oldu; Müslim'deki rivayette Ebû Umeyr diye bilinen çocuğun hastalandığı anlatılır. Ebû Talha bir gün evden çıkmışken çocuk vefat etti. Ümmü Süleym aile fertlerine, Ebû Talha'ya kendisi haber verene kadar bir şey söylememelerini tembihledi. Çocuğu yatağına yatırıp üstünü örttü.",
         "Ebû Talha akşam eve döndüğünde oğlunun durumunu sordu. Ümmü Süleym: \"Dinlendi, umarım rahatlamıştır\" dedi. Ebû Talha bunu iyiye yordu. Ümmü Süleym ona akşam yemeğini hazırladı, onunla vakit geçirdi. Sabaha doğru ise şöyle dedi: \"Bir topluluk bir komşularına emanet verse, sonra emanetini geri istediklerinde onu geri vermemekte direnirler mi?\" Ebû Talha \"Hayır\" deyince, \"O halde oğlunun ölümünü de bir emanetin geri alınması bil\" dedi. Ebû Talha buna içerleyip Peygamberimiz (s.a.v.)'e gitti ve olanı anlattı. Peygamberimiz (s.a.v.) onlara, geceleri için bereket dua etti (Müslim).",
         "Bu dua kabul oldu; Ümmü Süleym hamile kaldı. Doğumdan sonra Enes, çocuğu Peygamberimiz (s.a.v.)'e götürdü. Resûlullah bir hurma çiğneyip bebeğin damağına sürdü ve ona Abdullah adını verdi. Ensâr'dan bir kişi, bu bebeğin soyundan dokuz kişinin Kur'an'ı ezbere okuyan âlimler olduğunu aktarır (Buhârî, Müslim). Ümmü Süleym'in sabrı ve sağduyusu, Kur'an'daki \"Sabredenlere mükâfatları hesapsız ödenir\" (Zümer 10) müjdesini hatırlatır.",
         "Ümmü Süleym, Enes'i küçük yaşta Peygamberimiz (s.a.v.)'in hizmetine vermiştir. Enes uzun yıllar Resûlullah'ın hizmetinde kalmış, onun en çok hadis nakleden sahâbîlerinden biri olmuştur. Peygamberimiz (s.a.v.) de Ümmü Süleym'in evini ziyaret eder, orada dinlenirdi. Bu yakınlık, ailenin İslâm'a bağlılığının bir göstergesidir.",
         "Ümmü Süleym savaşlarda da geri durmadı. Müslim'deki rivayetlere göre Uhud'da yaralılara su taşıdı, Huneyn'de ise kuşağında bir hançer taşıdı; yanına yaklaşan olursa kendini savunmak istediğini söyledi. Ebû Talha da Uhud'da Peygamberimiz (s.a.v.)'in önünde kalkan olup onu okların hedefi olmaktan korumaya çalışan sahâbîlerdendi (Buhârî).",
         "Peygamberimiz (s.a.v.), Ümmü Süleym'in kıymetini şu sözle belirtmiştir: \"Cennete girdim, ayak sesi duydum. 'Bu kim?' dedim. 'Enes b. Mâlik'in annesi Gumeysâ bint Milhân' dediler\" (Müslim). Bu müjde, onun imanda sebat, sabır ve fedakârlığının karşılığı olarak rivayet edilir.",
     ],
     "dersler": ["Evlilikte asıl ölçü iman ve ahlâktır; Ümmü Süleym mehir olarak İslâm'ı istemiştir.", "Bir kimseye hakkı nazik, akılcı ve tutarlı bir dille anlatmak kalpleri açar.", "Musibette sabır ve teslimiyet, hikmetli bir üslupla birleşince huzur getirir.", "En sevilen maldan Allah yolunda harcamak, iyiliğin ve cömertliğin doruğudur.", "Dindar bir ana-baba, evlâtlarını ilme ve hizmete yönelterek nesillere bereket bırakır."]},
    {"id": "kabzuheyr", "tur": "dini", "emoji": "📜", "ad": "Kâ'b b. Züheyr ve Bürde", "kaynak": "İbn Hişâm, es-Sîre; İbn İshak; Hâkim, el-Müstedrek; Ebû Dâvûd, Libâs",
     "ozet": [
         "Kâ'b b. Züheyr, Arap şiirinin en büyük isimlerinden Züheyr b. Ebû Sülmâ'nın oğluydu. Şiirin kabilelerin dilinde bir hafıza, bir ün ve bir silâh olduğu bir devirde, şairlik onun hem mirası hem mesleğiydi. Kardeşi Büceyr de şairdi. İkisi de câhiliye kültürüyle yetişti; fakat Büceyr İslâm daveti karşısında Kâ'b'dan farklı bir tavır aldı.",
         "Hicretin sekizinci yılında, Peygamberimiz (s.a.v.) Mekke'nin fethinin ardından Tâif'ten dönmüştü. Bu sırada Büceyr Müslüman olmuş, kardeşi Kâ'b'a mektup yazarak durumu bildirmişti. Kâ'b ise Müslümanlığı kabul etmediği gibi, daha önce Peygamberimiz (s.a.v.)'e ve Müslümanlara yönelik hicivler yazmıştı. Siyer kaynaklarına göre, Peygamberimiz (s.a.v.) Mekke fethi sırasında bu tür hicivleri ağır biçimde sürdürenlerin bir kısmı için kan akıtılmasında sakınca olmadığını bildirmişti; Kâ'b da bunlar arasında zikredilir.",
         "Kâ'b, tehlikeyi hissedince çeşitli yerlere sığınmaya çalıştı. Rivayete göre kendisini koruyacak kimse bulamadı ve her tarafın kapandığını anladı. Kardeşi Büceyr de ona mektup yazıp, Peygamberimiz (s.a.v.)'in kendisine gelip tövbe edenleri bağışladığını bildirdi. Kâ'b da sonunda Medine'ye gitmeye karar verdi.",
         "Medine'ye geldiğinde sabah namazından sonra Peygamberimiz (s.a.v.)'in meclisine girdi. İbn İshak'ın aktardığına göre Kâ'b, Resûlullah'ın yanına oturdu ve elini onun eline koydu. Peygamberimiz (s.a.v.) onu tanımıyordu. Kâ'b: \"Ey Allah'ın Resûlü! Kâ'b b. Züheyr, tövbe edip Müslüman olmuş olarak sana gelse, onu kabul eder misin?\" diye sordu. Resûlullah \"Evet\" buyurunca, \"Ben Kâ'b b. Züheyr'im\" dedi.",
         "Bunun üzerine orada bulunan Ensâr'dan bir kişi Kâ'b'a doğru atılıp \"Ey Allah'ın Resûlü, bırak şu Allah düşmanının boynunu vurayım\" dedi. Peygamberimiz (s.a.v.) şöyle cevap verdi: \"Onu bırak. O tövbe ederek geldi, önceki halinden vazgeçti.\" Böylece Kâ'b bağışlandı.",
         "Ardından Kâ'b, Peygamberimiz (s.a.v.)'in huzurunda \"Bânet Suâd\" diye başlayan, kendisini bağışlamasını umduğu bir kaside okudu. Kasidenin bir beytinde, Resûlullah'ın kendisini tehdit ettiğini ancak onun affının umut edilen bir şey olduğunu söylüyordu. Bir başka beyitte ise Peygamberimiz (s.a.v.)'i etrafa ışık saçan bir nur ve \"Allah'ın kılıçlarından çekilmiş bir kılıç\" diye niteledi. Siyer kaynakları, bu kasidenin edebî olarak da çok değerli kabul edildiğini ve sonradan şerhlerle, tahmislerle çok ilgi gördüğünü belirtir.",
         "Rivayete göre Peygamberimiz (s.a.v.) kasideyi dinledikten sonra üzerindeki hırkasını (bürdesini) Kâ'b'ın omuzlarına attı. Bu sebeple kaside \"Kasîde-i Bürde\" olarak da anıldı. Başka bir rivayette Muâviye'nin, bu hırkayı Kâ'b'dan yüksek bir bedelle satın almak istediği, Kâ'b'ın ise Resûlullah'ın hediyesini kimseye vermeyeceğini söylediği aktarılır. Kâ'b'ın vefatından sonra hırkanın Muâviye'ye sonradan ulaştığı ve halifelerce saklandığı da nakledilir; bu ayrıntılar rivayet düzeyindedir.",
         "Kur'an'da bu hikâyeyle doğrudan ilgili bir ayet olmasa da, tövbe konusu şu ayetle hatırlanır: \"De ki: Ey kendi aleyhlerine haddi aşan kullarım! Allah'ın rahmetinden ümidinizi kesmeyin. Şüphesiz Allah bütün günahları bağışlar\" (Zümer 53, mealen). Peygamberimiz (s.a.v.) de \"Tövbe eden, hiç günah işlememiş gibidir\" buyurmuştur (İbn Mâce).",
         "Kâ'b b. Züheyr bundan sonra Müslümanlığı samimiyetle yaşadı. Şiirini artık İslâm'ın ve Peygamberimiz (s.a.v.)'in övgüsüne adadı. Bürde kasidesi yüzyıllar boyunca Müslümanlar arasında okundu; asıl tanınan Bürde'nin Busîrî'nin kasidesi olduğu bilinse de, Kâ'b'ın kasidesi bu isimle ilk akla gelen örnektir.",
     ],
     "dersler": ["Peygamberimiz (s.a.v.) tövbe ederek gelenleri affeder, geçmişi başa kakmazdı.", "Kişi dilinin ve kaleminin sorumluluğunu taşır; sözün incitici gücü büyüktür.", "Hiçbir günah, samimi tövbe önünde aşılmaz bir engel değildir.", "Yeteneğin hakka hizmetle kıymet kazanacağını Kâ'b'ın hayatı gösterir.", "Bir kardeşin yol göstermesi, insanı doğru kapıya yönlendirebilir."]},
    {"id": "vahsi", "tur": "dini", "emoji": "🏹", "ad": "Vahşî'nin Tövbesi", "kaynak": "Buhârî, Meğâzî 25; Furkân, 68-70; Zümer, 53; İbn Hişâm",
     "ozet": [
         "Vahşî b. Harb, Habeşistan asıllı bir köleydi; Mekkeli Cübeyr b. Mut'im'in hizmetinde bulunuyordu. Kaynaklarda mızrak atmada çok mahir olduğu anlatılır. Bedir Savaşı'nda Cübeyr'in amcası Tuaym b. Adî öldürülmüştü; Cübeyr, intikam olarak Hz. Hamza'yı öldürürse onu azat edeceğini söyledi.",
         "Uhud Savaşı'nda (Hicri 3) Vahşî, savaşın içinde Hz. Hamza'yı gözetledi. Buhârî'deki kendi anlatımına göre bir kayanın arkasına gizlendi; Hamza yaklaşınca mızrağını fırlattı ve onu şehit etti. Sonra ordunun arasından çekilip beklemeye koyuldu; asıl amacı özgür olmaktı. Mekke'ye dönünce azat edildi. Rivayetlere göre Ebû Süfyân'ın eşi Hind de Hamza'nın cesedine kötü muamelede bulundu. Peygamberimiz (s.a.v.) amcasının cesedini böyle görünce çok üzüldü.",
         "Aradan yıllar geçti. Mekke fethedilince Vahşî korkarak Tâif'e kaçtı. Tâif heyeti de Medine'ye gidip İslâm'ı kabul edince Vahşî çıkış yolu bulamadı. Kendisine, Peygamberimiz (s.a.v.)'in elçilere dokunmadığı söylendi. O da heyetle birlikte Medine'ye geldi ve Resûlullah'ın karşısına çıktı.",
         "Buhârî ve siyer rivayetlerine göre Peygamberimiz (s.a.v.) ona: \"Sen Vahşî misin?\" diye sordu. \"Evet\" dedi. \"Hamza'yı sen mi öldürdün?\" \"Sana ulaşan haber doğrudur\" dedi. Peygamberimiz (s.a.v.) ona olayı anlattırdı ve sonra: \"Yüzünü bana göstermemeye çalışabilir misin?\" buyurdu. Vahşî de bundan sonra Resûlullah'ın görüş alanına girmemeye özen gösterdi. Hz. Hamza'nın acısı Resûlullah'ın gönlünde tazeydi; bu, onun bağışlamayı reddetmesi değil, şahsî bir duygusal zorluktu.",
         "Rivayete göre Vahşî'nin Müslüman olması, tövbesine dair ayetlerin gelişiyle de ilişkilendirilir. Furkân Sûresi'nde tövbe eden müminler anlatılır: \"Onlar ki Allah ile beraber başka bir ilâha tapmazlar, Allah'ın haram kıldığı cana haksız yere kıymazlar, zina etmezler... Ancak tövbe eden, iman edip salih amel işleyenler müstesnadır; Allah onların kötülüklerini iyiliklere çevirir\" (Furkân 68-70, mealen). Bazı müfessirler, bu ayetlerin ve Zümer 53'ün Vahşî ile ilgili olabileceğini nakleder; ancak bu iniş sebebi rivayetleri kesin değildir, genel hükmü tövbe edenleri müjdelemektir.",
         "Zümer 53'te şöyle buyrulur: \"De ki: Ey kendi aleyhlerine haddi aşan kullarım! Allah'ın rahmetinden ümidinizi kesmeyin. Allah bütün günahları bağışlar. O, çok bağışlayan ve çok merhamet edendir\" (mealen). Peygamberimiz (s.a.v.) de İslâm'ın önceki günahları sildiğini bildirmiştir (Müslim).",
         "Vahşî, Müslüman olduktan sonra içindeki pişmanlığı gidermek istedi. Peygamberimiz (s.a.v.)'in vefatından sonra, Hz. Ebû Bekir döneminde yalancı peygamber Müseylime ile yapılan Yemâme Savaşı'na katıldı. Buhârî'deki rivayete göre Vahşî, Hz. Hamza'yı öldürdüğü aynı türden mızrağı Müseylime'ye fırlattı. Bir Ensârî de aynı anda ona kılıçla vurdu; hangisinin öldürdüğü kesin bilinmez. Vahşî, \"Eğer ben öldürdüysem, hem insanların en hayırlısını hem de en şerlisini öldürmüş oldum\" diye bunu anlatır.",
         "Kaynaklara göre Vahşî bir süre sonra Hıms'a yerleşti ve orada yaşadı. Hayatının son yıllarına dair ayrıntılar bazı rivayetlerde farklılık gösterir; bu nedenle burada onlara girmiyoruz. Önemli olan, önceden büyük bir günah işlemiş birinin gerçek bir tövbe ve değişimle, Müslümanlar arasında kabul görmesidir.",
         "Bu kıssa, İslâm'ın merhamet anlayışını gösterir. Peygamberimiz (s.a.v.) bir yandan şahsî acısını yaşamış, öte yandan kendisine gelen kişinin İslâm'ını kabul etmiştir. Tövbe, kul ile Allah arasındaki bir yöneliştir; kimse bir günahın büyüklüğü yüzünden umudunu yitirmemelidir.",
     ],
     "dersler": ["Allah'ın rahmeti her günahtan geniştir; tövbe kapısı ölüm anına kadar açıktır.", "Pişmanlık söz kadar davranışla da gösterilir; Vahşî telafi için gayret etmiştir.", "Yanlışlarımızın bedelini bazen kalbimizdeki iz olarak taşırız; bu, tövbeyi engellemez.", "Peygamberimiz (s.a.v.) acısına rağmen İslâm'ı kabul etmiş, merhameti ve adaleti birlikte yürütmüştür.", "Kimseyi geçmişiyle hükmetmemeli; samimi dönüşe kapı aralamalıyız."]},
    {"id": "ebueyyub", "tur": "dini", "emoji": "🏠", "ad": "Hz. Ebû Eyyûb el-Ensârî", "kaynak": "İbn Hişâm, es-Sîre; Buhârî, Savm; Müslim, Eşribe ve Sıyâm; Ebû Dâvûd, Cihâd",
     "ozet": [
         "Ebû Eyyûb el-Ensârî'nin asıl adı Hâlid b. Zeyd'dir. Hazrec kabilesinin Neccâroğulları koluna mensuptur ve Akabe biatlarının ardından Müslüman olan Medineli sahâbîlerdendir. Medine'de Peygamberimiz (s.a.v.)'e ev sahipliği yapma şerefine erişmesiyle tanınır.",
         "Peygamberimiz (s.a.v.) hicret ederek Medine'ye ulaşınca, herkes onu kendi evine davet etmek istedi. Devesinin yularını tutmak isteyenlere Resûlullah: \"Bırakın onu, o emir altındadır\" buyurdu. Deve bir süre dolaştı ve Neccâroğulları'nın yurdunda, Ebû Eyyûb'un evinin yakınında çöktü. Sonra tekrar kalkıp dolaştı ve geri dönüp aynı yere çöktü. Peygamberimiz (s.a.v.) \"Allah dilerse konaklayacağımız yer burasıdır\" buyurdu. Ebû Eyyûb hemen eşyaları evine taşıdı. Peygamberimiz (s.a.v.) \"Kişi, eşyasının yanındadır\" diyerek orada kalmayı kabul etti.",
         "Ebû Eyyûb'un evi iki katlıydı. Ebû Eyyûb, Peygamberimiz (s.a.v.)'in üst katta kalmasını istedi; kendisi ve ailesi altta olacaktı. Ancak Resûlullah, ziyaretçilerinin çokluğu sebebiyle alt katı daha uygun buldu. Ebû Eyyûb bu durumdan çok rahatsız oldu; \"Biz, Resûlullah'ın başının üzerinde mi yürüyeceğiz?\" diye endişelendi. Rivayete göre su testisi kırılınca, Ebû Eyyûb ve eşi suyun alta sızmasın diye üzerlerindeki tek örtüyle suyu sildi. Sonunda Resûlullah kat değiştirmeyi kabul etti.",
         "Peygamberimiz (s.a.v.) Ebû Eyyûb'un evinde yaklaşık yedi ay kaldı; Mescid-i Nebevî'nin ve odalarının inşası tamamlanınca oraya taşındı. Ebû Eyyûb, bu süre boyunca yemek hazırlar, Resûlullah'tan artanı yemeyi bir bereket bilirdi. Müslim'de, bir gün yemek hiç dokunulmadan geri geldiğinde, Ebû Eyyûb'un endişeyle gidip \"Haram mı kıldın?\" diye sorduğu anlatılır. Peygamberimiz (s.a.v.), içinde sarımsak bulunan yemeği hoşlanmadığı için yemediğini, haram olmadığını söyledi. Ebû Eyyûb da \"Senin hoşlanmadığından ben de hoşlanmam\" dedi.",
         "Ebû Eyyûb Bedir'de, Uhud'da, Hendek'te ve diğer bütün savaşlarda Peygamberimiz (s.a.v.)'le beraber bulundu. Savaşa gitmek, onun hayatının sürekli bir parçası oldu. Tevbe 41. ayet \"Hafif de olsanız ağır da olsanız savaşa çıkın\" mealindeydi ve Ebû Eyyûb yaşı ilerlese de bu ayeti gerekçe göstererek cihad etmekten geri durmazdı (Ebû Dâvûd, Tirmizî).",
         "Hadis rivayetlerinde de önemli bir yeri vardır. Ramazan orucunun ardından Şevval ayında altı gün oruç tutmanın bütün yıl oruç tutmak gibi olduğunu bildiren hadis, onun rivayetidir (Müslim). Hz. Ali döneminde de Ali'nin yanında yer aldığı, Hz. Ali'nin Basra'ya gitmesi üzerine Ebû Eyyûb'un da onun hilâfetine destek verdiği nakledilir.",
         "Muâviye döneminde, İstanbul'a düzenlenen seferde (yaklaşık Hicri 50-52) Ebû Eyyûb, yaşlı olduğu hâlde orduya katıldı. Peygamberimiz (s.a.v.)'in, \"Kayser'in şehrine ilk savaşan ordu bağışlanmıştır\" müjdesi (Buhârî) onu bu sefere teşvik etmiş olabilir. Seferde hastalandı. Kumandan Yezid b. Muâviye ziyaretine geldiğinde vasiyetini sordu; Ebû Eyyûb, ölünce cenazesini düşman topraklarında yürüyebildiğiniz en uzak noktaya götürüp gömmelerini istedi.",
         "Vefat edince, vasiyeti yerine getirildi ve kabri İstanbul surlarının yakınına yapıldı. Bizanslılar, mezarın tahrip edilmesi hâlinde Müslümanların kiliselerini yıkacaklarını söylediler; rivayete göre Müslümanlar mezarını korudu. Kabir, uzun zaman kaybolmuş sonra Fatih Sultan Mehmed'in İstanbul'u fethi sırasında Akşemseddin tarafından bulunduğu rivayet edilir. Üzerine türbe ve cami yapıldı; bugün Eyüpsultan semti adını ondan alır.",
         "Ebû Eyyûb'un hayatı ev sahipliğinden cihada, hadis rivayetinden vasiyetine kadar sade bir hizmetkârlık çizgisinde ilerlemiştir. En büyük misafire evini açan bu sahâbî, hayatının sonunda da İslâm'ın uzak topraklarına açılma gayretini sürdürmüştür.",
     ],
     "dersler": ["Peygamberimiz (s.a.v.)'e hizmet, adab ve sevgiyle yapıldığında şereftir.", "Misafire ikramda en güzeli vermek ve onu rahat ettirmek için çaba göstermek gerekir.", "Yaşlılık, hizmet ve sorumluluktan kaçmak için bahane değildir.", "Sahâbenin Peygamberimiz (s.a.v.)'e karşı edebi, sevgi ile saygının birleşmesidir.", "İyilik zamanla unutulmaz; Eyüpsultan bu sahâbîyi bugün de yaşatır."]},
    {"id": "halid", "tur": "dini", "emoji": "🗡️", "ad": "Hz. Hâlid b. Velîd", "kaynak": "Buhârî, Meğâzî 44; Buhârî, Cihâd; İbn Hişâm, es-Sîre; Taberî, Târîh",
     "ozet": [
         "Hâlid b. Velîd, Kureyş'in Mahzûm koluna mensuptur. Babası Velîd b. Mugîre, Mekke'nin önde gelenlerindendi. Hâlid küçük yaşta binicilik, kılıç ve savaş stratejisinde ün yapmış, kısa sürede Kureyş'in en yetenekli süvari komutanlarından biri olmuştur.",
         "Uhud Savaşı'nda Hâlid, Kureyş süvarisinin komutanlarındandı. Müslüman okçular önce müşrikleri geri püskürtmüş, ancak bazıları tepeden ayrılıp ganimete yönelince, Hâlid bu boşluğu fark etti ve arkadan saldırıya geçti. Müslümanlar zor bir duruma düştü. Peygamberimiz (s.a.v.) de bu savaşta yaralanmıştı. Bu olay, Hâlid'in askerî yeteneğini gösterdiği gibi, Müslümanlara itaatin ve emre uymanın önemini de öğretti.",
         "Hudeybiye'de de Hâlid Kureyş süvarisi olarak Müslümanların karşısında bulundu. Siyer kaynaklarında, Müslümanların namaz kıldığı sırada saldırı fırsatı kollandığı, bunun üzerine namaz sırasındaki korku halini düzenleyen hükmün (salâtü'l-havf) indirildiği rivayet edilir. Ancak Hudeybiye antlaşması sonrasında Hâlid'in kalbinde değişim başladı. Rivayete göre kardeşi Velîd b. Velîd, Müslüman olmuştu ve Peygamberimiz (s.a.v.) Hâlid'i sormuştu; Hâlid'in gönlü İslâm'a ısınmaya başladı. Bu ayrıntı rivayet düzeyindedir.",
         "Hicretin sekizinci yılının başında Hâlid, Amr b. Âs ve Osman b. Talha ile birlikte Medine'ye gelip Müslüman oldu. Peygamberimiz (s.a.v.)'e biat etti ve günahlarının bağışlanması için dua istedi. Peygamberimiz (s.a.v.), İslâm'ın geçmiş günahları sildiğini bildirdi. Hâlid bundan sonra kılıcını Allah yolunda kullanacaktı.",
         "Mûte Savaşı (Hicri 8), Hâlid'in İslâm tarihindeki yerini pekiştirdi. Peygamberimiz (s.a.v.) komutanları sırasıyla Zeyd b. Hârise, Cafer b. Ebû Tâlib ve Abdullah b. Revâha olarak belirlemişti. Üçü de şehit düşünce ordu dağılma tehlikesi yaşadı. Sâbit b. Akram sancağı alıp Hâlid'e verdi ve Müslümanlar Hâlid'in komutasında toplandı. Hâlid, ordunun düzenini değiştirip düşmanı yanıltarak ordunun büyük bir kayıp vermeden Medine'ye dönmesini sağladı. Buhârî'de, bu savaşta elinde dokuz kılıcın kırıldığı nakledilir.",
         "Peygamberimiz (s.a.v.), daha haber ulaşmadan Medine'de minberde sahâbeye durumu bildirmişti. Sancağı önce Zeyd'in aldığını, onun şehit olması üzerine Cafer'in, ardından Abdullah b. Revâha'nın aldığını ve şehit olduklarını; sonra \"Allah'ın kılıçlarından bir kılıcın\" sancağı aldığını ve Allah'ın Müslümanlara fetih verdiğini bildirdi (Buhârî). Hâlid bu olaydan sonra \"Seyfullah\" yani Allah'ın kılıcı lakabıyla anıldı.",
         "Mekke fethinde ve Huneyn'de Hâlid komutanlardan biriydi. Peygamberimiz (s.a.v.) onu Cüzeyme oğulları kabilesine gönderdi; Hâlid orada bazı kişileri esir alıp öldürdü. Müslüman olduklarını belirten sözleri onun yanlış anlamasıyla ilgili tartışma çıkınca Peygamberimiz (s.a.v.) ellerini kaldırıp \"Allahım, Hâlid'in yaptığından sana sığınırım\" buyurdu ve diyetlerini ödetti (Buhârî). Bu olay, büyük komutanların bile hata yapabileceğini, ama Peygamberimiz (s.a.v.)'in adalet ve hesap sorma ilkesinden taviz vermediğini gösterir.",
         "Peygamberimiz (s.a.v.)'in vefatından sonra, Hz. Ebû Bekir döneminde Hâlid; irtidat edenlere ve yalancı peygamberlere karşı yapılan savaşlarda başkomutanlardan biri oldu. Yemâme'de Müseylime'ye karşı zafer kazandı. Sonrasında Irak'a ve Şam'a giderek Yermük gibi kritik muharebelerde yer aldı. Hz. Ömer döneminde komutanlıktan alındı. Rivayetlere göre Hâlid bunu sadakatle karşıladı ve askerlik yapmaya devam etti; azlin sebebi olarak, halkın zaferi kişiden değil Allah'tan bilmesi gerektiği gösterilir.",
         "Hâlid, Hicri 21 (642) yılında Hıms'ta vefat etti. Yaygın rivayete göre vücudunda kılıç ve ok yarası taşımadığı bir karış yer yoktu; yine de yatağında vefat ediyordu. Ölümünde şehadet arzusunu gerçekleştirememenin hüznünü dile getirdiği nakledilir.",
     ],
     "dersler": ["İslâm, geçmişteki düşmanı bile samimi iman ile en büyük hizmetkâr yapabilir.", "Yetenek, Allah yoluna yönelince büyük hayırlara vesile olur.", "Emre itaat, özellikle zor anlarda, zaferin en önemli şartlarındandır.", "Büyük başarılar kişiye değil Allah'a ait bilinmelidir; Hz. Ömer'in uyarısı bunu hatırlatır.", "Hata yapıldığında Peygamberimiz (s.a.v.) gibi sorumluluk alınmalı, telafi yoluna gidilmelidir."]},
    {"id": "musadogum", "tur": "sure", "emoji": "🧺", "ad": "Hz. Mûsâ'nın Doğumu ve Nil'e Bırakılması", "kaynak": "Kasas, 3-13; Tâhâ, 37-40",
     "ozet": [
         "Hz. Mûsâ'nın hayatı, daha doğmadan önce zorlu bir imtihanın içinde başlar. Kur'an, Firavun'un yeryüzünde azgınlık ettiğini, halkını fırkalara ayırdığını ve bir topluluğu, yani İsrailoğullarını zayıf düşürdüğünü bildirir. Kasas sûresine göre Firavun onların oğullarını boğazlatıyor, kadınlarını ise sağ bırakıyordu. Çünkü o, bozguncuların önde gelenlerindendi. Hz. Mûsâ işte böyle bir zulüm ortamında dünyaya geldi.",
         "Allah, Mûsâ'nın annesine vahyetti. Mealen şöyle buyurdu: Onu emzir. Başına bir tehlike geleceğinden korkarsan onu denize bırak. Korkma, üzülme. Biz onu sana geri döndüreceğiz ve onu peygamberlerden kılacağız. Tâhâ sûresi aynı olayı hatırlatırken, çocuğun bir sandığa konulup denize bırakılmasını, denizin de onu kıyıya atmasını anlatır. Bu emir, bir annenin yüreğinin kaldırabileceği en ağır emirlerden biriydi. Ama vaat de Allah'tandı.",
         "Sandık akıntıyla Firavun'un ailesinin eline ulaştı. Kur'an, onların çocuğu kendilerine düşman ve keder olsun diye aldıklarını belirtir. Allah'ın tedbiri ile Firavun'un sarayında, ileride o sarayın zulmünü yıkacak çocuk büyümeye başlıyordu. Tâhâ sûresinde Allah, Hz. Mûsâ'ya şöyle seslenir: Ben sana kendimden bir sevgi bıraktım ki gözümün önünde yetiştirilesin.",
         "Firavun'un hanımı, çocuğu görünce kocasına şöyle dedi: Bu, benim de senin de gözümüzün aydınlığıdır, onu öldürmeyin. Belki bize faydası dokunur ya da onu evlat ediniriz. Kur'an, onların neyin içinde olduklarını fark etmediklerini söyler. Müfessirler Firavun'un hanımının adını Âsiye olarak anarlar. Kur'an ise onu Tahrîm sûresinde, Allah'tan kendisine cennette bir ev isteyen ve inananlara örnek gösterilen bir hanım olarak zikreder.",
         "Bu sırada Mûsâ'nın annesinin yüreği boşalmıştı. Kur'an, Allah onun kalbine sabır vermeseydi, neredeyse durumu açığa vuracağını bildirir. Allah, kalbini bağladı ki inananlardan olsun. Anne, kızına yani Mûsâ'nın kız kardeşine, çocuğun izini sürmesini söyledi. Kız, onları fark ettirmeden uzaktan baktı.",
         "Allah, Mûsâ'yı daha önceden süt annelerine haram kılmıştı, yani çocuk kimsenin sütünü emmiyordu. Saraydakiler çaresiz kalınca kız kardeşi öne çıktı ve şöyle dedi: Size onu sizin adınıza yetiştirecek ve ona iyi bakacak bir aile göstereyim mi? Böylece çocuk annesine döndü. Kur'an bunun gayesini açıkça söyler: Gözü aydın olsun, üzülmesin ve Allah'ın vaadinin gerçek olduğunu bilsin. Ama insanların çoğu bilmez.",
         "Mûsâ ergenlik çağına erip olgunlaşınca Allah ona hüküm ve ilim verdi. Kur'an, iyilik edenleri böyle mükâfatlandırdığını söyler. Tâhâ sûresi ise Hz. Mûsâ'ya hatırlatır: Seni bir sıkıntıdan kurtardık, seni nice imtihanlardan geçirdik. Hayatı boyunca onu şekillendiren bu başlangıç, bir şeyi çok net gösterir: Allah'ın takdir ettiği, hiçbir güç tarafından engellenemez.",
         "Firavun'un çocukları öldürerek korunmaya çalıştığı iktidar, tam da onun evinde yetişen çocuk eliyle sarsılacaktı. Zalim, tedbirini alırken Allah da kendi planını işliyordu. Kur'an'ın başka bir yerinde buyrulduğu gibi, onlar bir tuzak kurdular, Allah da tuzak kurdu. Allah, tuzak kurucuların en hayırlısıdır.",
         "Kasas sûresinin bu bölümü, Allah'ın iradesini açıkça ilan eder: Biz, yeryüzünde zayıf bırakılanlara lütufta bulunmak, onları önderler yapmak ve mirasçılar kılmak istiyoruz. Firavun'a ve ordularına ise korktukları şeyi onlar eliyle göstereceğiz. Hz. Mûsâ'nın doğumu, bu vaadin ilk adımıydı. Çaresiz görünen bir anne, denizdeki bir sandık ve sarayda büyüyen bir bebek, tarihin akışını değiştirecek olayın sessiz başlangıcını oluşturdu.",
         "Bu kıssada annenin tevekkülü ve teslimiyeti de öne çıkar. O, evladını denize bırakmak gibi akla ters gelen bir emri yerine getirdi. Sonunda hem evladına kavuştu hem de onun peygamberliğine şahit oldu. İbret, sonucu bilmeden Allah'a güvenebilmekte yatar.",
     ],
     "dersler": ["Allah'ın takdiri, zalimlerin bütün tedbirlerinden üstündür.", "Tevekkül, sebeplere sarılmayı bırakmak değil, sonucu Allah'a bırakmaktır.", "Allah'ın vaadi haktır; bazen en zor emrin içinde en büyük kurtuluş saklıdır.", "Anne sevgisi ve teslimiyeti, Kur'an'da övülen bir örnektir.", "Hz. Mûsâ'yı Firavun'un sarayında yetiştirmek, Allah'ın zalime karşı ince tedbirine bir örnektir."]},
    {"id": "medyen", "tur": "sure", "emoji": "🐑", "ad": "Hz. Mûsâ ve Medyen Kızları", "kaynak": "Kasas, 21-28",
     "ozet": [
         "Hz. Mûsâ, bir kavgaya karışıp istemeden bir Kıptî'nin ölümüne sebep olunca Mısır'da büyük bir tehlikenin içine düştü. Şehrin ucundan koşarak gelen bir adam ona, ileri gelenlerin kendisini öldürmeyi görüştüklerini haber verdi ve çıkıp gitmesini öğütledi. Kur'an'a göre Mûsâ, korkarak ve etrafı gözleyerek şehirden çıktı. Mealen şöyle dua etti: Rabbim, beni zalimler topluluğundan kurtar.",
         "Yönünü Medyen'e çevirdiğinde, nereye gittiğini bilmeyen bir yolcunun duasıyla konuştu: Umarım Rabbim beni doğru yola iletir. Kur'an, Mûsâ'nın Medyen'in suyuna varışını anlatır. Orada insanlardan bir topluluğun hayvanlarını suladığını gördü. Onların gerisinde ise iki kadın, hayvanlarını geri tutarak bekliyordu.",
         "Mûsâ onlara sordu: Sizin dertiniz ne? Kadınlar, çobanlar çekilmeden hayvanlarını sulayamadıklarını, babalarının da çok yaşlı bir adam olduğunu söylediler. Mûsâ, Mısır'dan yorgun ve yalnız çıkmış bir yolcu olmasına rağmen onlara yardım etti, hayvanlarını suladı. Sonra gölgeye çekildi ve şöyle dua etti: Rabbim, bana indireceğin her hayra muhtacım.",
         "Bu duanın hemen ardından kadınlardan biri, hayâ içinde yürüyerek ona geldi. Şöyle dedi: Babam, bizim için su verdiğin karşılığında sana ücret vermek üzere seni çağırıyor. Mûsâ ona gittiğinde başından geçenleri anlattı. Yaşlı adam ona şöyle dedi: Korkma, zalimler topluluğundan kurtuldun. Kur'an'da bu yaşlı adamın ismi geçmez. Pek çok müfessir onun Hz. Şuayb olduğunu söylese de bu konuda âlimler arasında farklı görüşler vardır.",
         "Kızlardan biri babasına şöyle dedi: Babacığım, onu ücretle tut. Çünkü tutacağın kişilerin en hayırlısı, güçlü ve güvenilir olandır. Bu cümle, iş ilişkisinde aranacak iki ölçüyü verir: yetenek ve emanete bağlılık. Bunlar, ister çobanlık olsun ister devlet yönetimi, her görevde aranacak vasıflardır.",
         "Adam sonra Mûsâ'ya teklifini yaptı. Mealen şöyle dedi: İki kızımdan birini sana nikâhlamak istiyorum. Şartım şudur: Bana sekiz yıl çalışacaksın. Eğer on yıla tamamlarsan o senin tarafından bir lütuf olur. Sana zorluk çıkarmak istemem. İnşallah beni salihlerden bulursun. Bu teklif açık, adil ve karşılıklı rıza esasına dayanıyordu.",
         "Mûsâ ise şöyle cevap verdi: Bu, seninle benim aramda bir sözleşmedir. Bu iki süreden hangisini tamamlarsam, bana karşı bir haksızlık olmasın. Allah da söylediklerimize vekildir. Kur'an burada Mûsâ'nın hangi süreyi tamamladığını söylemez. İbn Abbas'tan nakledilen bir rivayette, Mûsâ'nın bu iki sürenin daha uzun ve daha hayırlı olanını, yani on yılı tamamladığı bildirilir.",
         "Süreyi bitirdikten sonra Mûsâ ailesiyle birlikte yola çıktı. Kasas sûresinin devamında Tûr tarafında bir ateş gördüğünü ve peygamberliğinin orada başladığını okuruz. Yani Mûsâ'yı Medyen yılları, Firavun'un sarayında yetişen şehzadeden, Allah'ın konuştuğu bir elçiye hazırladı. Mısır'dan korkarak çıkan genç, yıllar sonra aynı Mısır'a Allah'ın elçisi olarak dönecekti.",
         "Kıssada dikkat çeken bir başka nokta, Mûsâ'nın duasındaki sadeliktir. Gücü tükenmiş, yurdundan ayrılmış, hiçbir şeyi olmayan bir insan, Allah'a ne istediğini bile ayrıntılandırmadan, sadece hayra muhtaç olduğunu söyler. Hemen ardından gelen kızın davetini Kur'an, bu duanın karşılığı gibi sunar. Aynı zamanda iki kızın, kalabalığın arasına karışmayıp beklemesi, kadının toplum içindeki ağırbaşlılığına dair güzel bir örnektir.",
         "Bu kıssa, yardım etmenin karşılık beklemeden yapıldığında bile Allah katında karşılıksız kalmadığını gösterir. Mûsâ, aç ve yorgunken bile iki kadına yardım etti, sonra Allah'tan hayır diledi. Rabbi ona barınak, iş, aile ve huzur nasip etti.",
     ],
     "dersler": ["Yardımsever olmak, yoksulluk ve yolculuk içinde bile terk edilmemesi gereken bir değerdir.", "Hayâ, kadının ve erkeğin ahlakında övülen bir güzelliktir.", "Güçlü ve güvenilir olmak, her işte aranması gereken iki temel ölçüdür.", "Allah'a yönelip hayır istemek, beklenmedik yerlerden rızık kapısı açar.", "Sözleşmelerde açık konuşmak ve verilen sözü tutmak peygamber ahlakındandır."]},
    {"id": "harun", "tur": "sure", "emoji": "🤝", "ad": "Hz. Hârûn", "kaynak": "Tâhâ, 29-36, 90-94; A'râf, 142, 150; Meryem, 53",
     "ozet": [
         "Hz. Hârûn, Kur'an'da Hz. Mûsâ'nın kardeşi ve yardımcısı olarak anılan bir peygamberdir. Hakkında verilen bilgiler sınırlıdır. Bu yüzden burada yalnızca Kur'an'ın bildirdikleriyle yetinilecektir. Onun hikâyesi, bir davanın tek başına değil, güvenilir bir yoldaşla taşındığını gösterir.",
         "Allah, Mûsâ'ya Firavun'a gitmesini emredince Mûsâ şöyle dua etti: Rabbim, göğsümü genişlet, işimi kolaylaştır, dilimdeki düğümü çöz ki sözümü anlasınlar. Ailemden bana bir vezir ver: kardeşim Hârûn'u. Onunla belimi kuvvetlendir ve onu işimde ortak kıl ki seni çok tesbih edelim ve çok zikredelim. Sen bizi görensin. Allah'ın cevabı kısa ve netti: İstediğin sana verildi, ey Mûsâ.",
         "Kasas sûresinde Mûsâ, kardeşinin kendisinden daha açık dilli olduğunu belirtir ve onu da yardımcı olarak göndermesini ister. Allah, kolunu kardeşiyle güçlendireceğini ve onlara bir delil vereceğini bildirir. Böylece Hârûn, peygamberlik görevinin başında Mûsâ'nın yanındaydı. Allah ikisine Firavun'a gitmelerini emretti ve ona yumuşak söz söylemelerini tembihledi. Belki öğüt alır ya da korkardı.",
         "Hârûn'un imtihanı, Mûsâ'nın Tûr'a gittiği günlerde yaşandı. Mûsâ, A'râf sûresine göre kardeşine şöyle dedi: Kavmim içinde benim yerime geç, ıslah et ve bozguncuların yoluna uyma. Ancak Mûsâ'nın yokluğunda İsrailoğulları Sâmirî'nin kurduğu tuzağa kandı ve altından yapılmış bir buzağıya yöneldi.",
         "Tâhâ sûresi, Hârûn'un daha en başta kavmine seslendiğini bildirir. Mealen şöyle dedi: Ey kavmim, siz bununla sınanıyorsunuz. Sizin Rabbiniz Rahman'dır. Bana uyun ve emrime itaat edin. Fakat onlar, Mûsâ dönene kadar buna tapmaktan vazgeçmeyeceklerini söylediler.",
         "Mûsâ döndüğünde kavmini bu hâlde görünce çok öfkelendi. Kardeşine şöyle sordu: Ey Hârûn, onların saptığını gördüğünde seni bana uymaktan ne alıkoydu? Benim emrime karşı mı geldin? Hârûn'un cevabı, hem şefkatli hem de gerekçeli idi: Ey anamın oğlu, sakalımı ve başımı tutma. Ben, sen bunu İsrailoğulları arasına ayrılık soktun ve sözümü gözetmedin dersin diye korktum.",
         "A'râf sûresindeki ifadesi ise onun yalnız kaldığını gösterir: Kavim beni zayıf buldu ve neredeyse beni öldürüyorlardı. Düşmanları bana güldürme ve beni zalimler topluluğuyla bir tutma. Bu sözlerden anlaşıldığına göre Hârûn, görevini yapmış, ancak kavmin direnci karşısında ayrılığı da göze alamamıştı.",
         "Mûsâ'nın tepkisi çok anlamlıdır. Kardeşinin mazeretini dinledi ve şöyle dua etti: Rabbim, beni ve kardeşimi bağışla ve bizi rahmetinin içine al. Sen merhametlilerin en merhametlisisin. Allah Hârûn'u zâlimlerden saymadı. Meryem sûresinde ise şöyle buyurulur: Rahmetimizden ona kardeşi Hârûn'u peygamber olarak bağışladık.",
         "Hârûn'un Kur'an'daki portresi, sadakat ve sabırla çizilmiştir. O, Mûsâ'nın gölgesinde kalmayı bir eksiklik olarak görmedi. Peygamberlik görevinin bölüşülmesini Allah'ın bir lütfu olarak karşıladı. Kavmi saptığı zaman da onları uyarmaktan geri durmadı. Ancak güç dengesi aleyhine olunca bile ümmetin birliğini ve kardeşliği gözetmesi, liderlikte hikmetin sadece cesaretten ibaret olmadığını gösterir.",
         "Hz. Peygamber'in Tebük seferi sırasında Hz. Ali'ye söylediği söz, bu kardeşliğe işaret eder. Buhârî ve Müslim'deki rivayete göre ona şöyle buyurdu: Mûsâ'ya göre Hârûn'un konumunda olmak seni memnun etmez mi? Ancak benden sonra peygamber yoktur. Böylece Hârûn, vekâlet ve yardımcılık konusunda örnek bir isim olarak hafızalarda kaldı.",
     ],
     "dersler": ["Büyük bir davayı taşımak için güvenilir, samimi bir yoldaşa ihtiyaç vardır.", "Hz. Mûsâ'nın duası, ekip çalışmasının ve yardımlaşmanın değerini gösterir.", "Kavmin sapması karşısında kardeşler arasında ayrılık çıkarmamak, sabır ve hikmet ister.", "Hata karşısında öfke ile merhamet, dua ile birleştiğinde adalet doğar.", "Peygamberlerin kıssalarında Kur'an'ın verdiği bilgiyle yetinmek, doğru bir edeptir."]},
    {"id": "ishak", "tur": "sure", "emoji": "🌱", "ad": "Hz. İshak ve Hz. Yâkub", "kaynak": "Hûd, 69-73; Sâffât, 112-113; Yûsuf, 6; Bakara, 132-133",
     "ozet": [
         "Hz. İshak, Hz. İbrâhim'in oğlu ve Hz. Yâkub'un babasıdır. Kur'an onu peygamberlerin soyundan gelen, salih ve seçkin bir peygamber olarak anar. Hakkında Kur'an'ın verdiği bilgiler kısa ve öz olduğu için bu yazı da o sınırlar içinde kalacaktır.",
         "Hz. İshak'ın müjdesi, Hz. İbrâhim'in evine gelen misafirlerle gelir. Hûd sûresine göre elçiler İbrâhim'e müjde ile geldiler ve selâm verdiler. İbrâhim de selâm verdi ve çok geçmeden kızartılmış bir buzağı getirdi. Fakat misafirlerin yemeğe ellerini uzatmadığını görünce onlardan şüphelendi ve içinde bir korku duydu. Elçiler şöyle dedi: Korkma, biz Lût kavmine gönderildik.",
         "Bu sırada İbrâhim'in hanımı da orada ayaktaydı. Kur'an'da adı geçmeyen bu hanım güldü. Allah, ona İshak'ı ve İshak'ın ardından Yâkub'u müjdeledi. Hanım şaşkınlıkla şöyle dedi: Vay halime! Ben yaşlı bir kadınken ve şu kocam da ihtiyarken mi doğuracağım? Gerçekten bu şaşılacak bir şey. Melekler cevap verdi: Allah'ın emrine mi şaşıyorsun? Ey ev halkı, Allah'ın rahmeti ve bereketleri üzerinizdedir. Şüphesiz O, övülmeye layık ve yücedir.",
         "Sâffât sûresi aynı müjdeyi İbrâhim'in duasının mükâfatı olarak anlatır. Hz. İbrâhim, Hz. İsmâil'in müjdelendiği ve kendisine büyük bir imtihanın yaşandığı bölümün ardından şöyle buyurulur: Ona salihlerden bir peygamber olarak İshak'ı müjdeledik. Ona ve İshak'a bereket verdik. Onların soyundan iyilik edenler de var, kendi nefsine açıkça zulmedenler de. Bu ayet, bereketin soy olmaktan çok amel ve imanla ilgili olduğunu hatırlatır.",
         "İshak'ın zürriyeti Kur'an'da önemli bir yer tutar. Enbiyâ sûresi, Allah'ın İbrâhim'e İshak'ı ve fazladan Yâkub'u bağışladığını, hepsini salih kıldığını söyler. Yâkub'a İsrâil denir. Peygamberler zinciri İsrailoğullarında bu soydan sürer. Yûsuf sûresinde Hz. Yâkub, Yûsuf'a şöyle der: Rabbin seni seçecek ve sana rüyaların yorumunu öğretecek. Daha önce atalarının, İbrâhim ve İshak'ın üzerinde nimetini tamamladığı gibi, senin ve Yâkub ailesinin üzerinde de tamamlayacak.",
         "Bakara sûresi, bu soyun en önemli mirasını nakleder. İbrâhim ve Yâkub oğullarına şöyle vasiyet ettiler: Ey oğullarım, Allah sizin için bu dini seçti. O hâlde ancak Müslüman olarak ölün. Ardından Yâkub, ölüm döşeğindeyken oğullarına şunu sordu: Benden sonra neye kulluk edeceksiniz? Onlar şöyle cevap verdi: Senin ilahına ve babaların İbrâhim, İsmâil ve İshak'ın ilahına, tek bir ilaha kulluk edeceğiz. Biz O'na teslim olanlarız.",
         "Bu ayetlerde İshak, tevhid mirasının halkalarından biri olarak anılır. Büyük bir olay yaşamış gibi anlatılmaz, ama bir ailenin imanı nesilden nesile nasıl taşıdığını gösterir. Hz. Peygamber'in şu hadisi bu zinciri hatırlatır: Kerîm oğlu kerîm oğlu kerîm oğlu kerîmdir: Yûsuf b. Yâkub b. İshak b. İbrâhim. Bu hadis Buhârî'de geçer.",
         "Bazı âlimler, İbrâhim'in kurban etmeye yöneldiği oğlun İshak olduğunu söylemiş, çoğunluk ise İsmâil olduğunu belirtmiştir. Kur'an bu oğlun ismini açıkça vermez. Bu yazı bu tartışmaya girmeden, Kur'an'ın açık verdiği bilgilerle yetinir.",
         "Bu kıssalarda ortak bir çizgi vardır: Allah'ın müjdesi, insan ölçülerinin dışında gerçekleşir. Yaşlı bir çiftin evlat sahibi olması, sonra o evladın soyundan bir peygamberler silsilesinin çıkması, Allah'ın kudretine ve rahmetine işaret eder. Kur'an, İshak ve Yâkub'u anarken onları güç ve basiret sahibi, âhiret yurdunu hatırlayan seçkin kullar olarak tanıtır. Onların asıl değeri, soyun şerefinden değil, bu bilinçten gelir.",
         "Hz. İshak'ın hayatından kalan en önemli ders, imanın nesiller arası bir emanet olduğudur. Bir baba, yalnız mal ve mülk bırakmaz. Dua bırakır, ahlak bırakır ve çocuklarına nasıl bir Rabbe kulluk edeceklerini öğretir.",
     ],
     "dersler": ["Allah'ın vaadine yaşlılık ve imkânsızlık engel olmaz.", "Bereket soyla değil, iman ve salih amelle gelir.", "İmanın nesilden nesile aktarılması, bir ailenin en büyük mirasıdır.", "Misafirperverlik, peygamber evinin ahlakı olarak Kur'an'da övülür.", "Kur'an'ın kısa geçtiği yerlerde ayrıntı uydurmamak, edebin gereğidir."]},
    {"id": "nemrut", "tur": "sure", "emoji": "🔥", "ad": "Hz. İbrâhim ve Nemrut", "kaynak": "Bakara, 258; Enbiyâ, 51-70; Ankebût, 24",
     "ozet": [
         "Hz. İbrâhim, putperest bir toplumda, kendi babasının ve kavminin hatasını yüzlerine karşı söylemekten çekinmeyen bir peygamberdir. Bakara sûresine göre, Allah kendisine hükümdarlık verdiği için İbrâhim'le Rabbi hakkında tartışan bir kişi vardı. Kur'an onun adını vermez. Tefsir ve tarih kaynaklarında genellikle Nemrut olarak anılır.",
         "Enbiyâ sûresinde babasına ve kavmine şöyle sordu: Şu karşısında kendinizi bağladığınız heykeller nedir? Onlar şöyle cevap verdi: Babalarımızı onlara tapar bulduk. İbrâhim ise açıkça dedi: Hiç şüphesiz siz de babalarınız da apaçık bir sapıklık içindesiniz. Onlar şaşırdı: Bize gerçeği mi getirdin yoksa şaka mı yapıyorsun?",
         "İbrâhim'in cevabı net idi: Hayır, sizin Rabbiniz göklerin ve yerin Rabbidir, onları yaratandır ve ben bunun şahitlerindenim. Bir gün onlara kendi yolunu göstermek için şöyle dedi: Allah'a andolsun, siz arkanızı dönüp gittikten sonra putlarınıza bir tuzak kuracağım. Bayram günü halk şehir dışına çıkınca, putları paramparça etti. Yalnız büyüklerini bıraktı. Belki ona başvururlardı.",
         "Kavmi geri döndüğünde putları parçalanmış buldu. Birbirlerine şöyle dediler: Bunu ilahlarımıza kim yaptı? O gerçekten zalimlerdendir. Bir kısmı şöyle dedi: Bir genç duyduk, onlardan bahsediyordu, ona İbrâhim derler. Onu insanların gözü önüne getirdiler. Sorguladılar: Bunu ilahlarımıza sen mi yaptın, ey İbrâhim?",
         "İbrâhim şöyle cevap verdi: Hayır, bunu şu büyükleri yaptı. Konuşabiliyorlarsa onlara sorun. Bu sözün bir amacı vardı, onların kendi içlerine dönmesini sağlamak. Kur'an'a göre kendi kendilerine dönüp şöyle dediler: Siz zalimlersiniz. Sonra başları eğildi ve şunu söylediler: Sen bunların konuşmadıklarını biliyorsun. İbrâhim şöyle karşılık verdi: O hâlde Allah'ı bırakıp size hiçbir fayda ve zarar veremeyen şeylere mi tapıyorsunuz? Size de Allah'ı bırakıp taptıklarınıza da yazıklar olsun. Hâlâ akıl etmeyecek misiniz?",
         "Putperestlerin cevabı, delilleri bitince şiddete başvuran zalimlerin hep tuttuğu yoldu. Şöyle dediler: Onu yakın ve ilahlarınıza yardım edin. Ankebût sûresi onların bu cevabını şöyle özetler: Kavminin cevabı ancak şu oldu: Onu öldürün ya da yakın. Rivayetlere göre büyük bir odun yığını hazırlandı ve ateş yakıldı. Hz. İbrâhim'in mancınıkla atıldığı bilgisi rivayet olarak nakledilir.",
         "Allah'ın emri ise şöyleydi: Ey ateş, İbrâhim'e karşı serin ve selâmet ol. Onlar ona bir tuzak kurmak istedi, biz de onları en çok zarar edenler yaptık. Ankebût sûresi de, Allah'ın onu ateşten kurtardığını bildirir. İbn Abbas'tan Buhârî'de nakledilen rivayete göre İbrâhim ateşe atıldığında son sözü şu olmuştur: Hasbünallâhü ve ni'mel vekîl, yani Allah bize yeter, O ne güzel vekildir.",
         "Bakara sûresindeki tartışma ise ayrı bir sahnedir ve Hz. İbrâhim'in delil gücünü gösterir. İbrâhim, Rabbim hayat verir ve öldürür dedi. Hükümdar ise ben de hayat veririm ve öldürürüm diye iddia etti. İbrâhim şöyle dedi: Allah güneşi doğudan getiriyor, sen de onu batıdan getir. Kur'an, inkâr eden kişinin şaşırıp kaldığını bildirir. Çünkü Allah zalimler topluluğunu doğru yola iletmez.",
         "Bu kıssada Hz. İbrâhim'in imanı, yıldız, ay ve güneşin batıp gitmesiyle Allah'ı arayan bir akılla başlar ve ateşin içinde tevekkülle taçlanır. En büyük ders, hakkı söyleyenin tek başına kalsa bile Allah'ın onu tek bırakmayacağıdır.",
     ],
     "dersler": ["Hak, tek başına söylense bile hakikattir; çoğunluk doğruluğun ölçüsü değildir.", "Ataların yoluna körü körüne uymak, Kur'an'ın eleştirdiği bir tutumdur.", "Delili bitenin başvurduğu yol çoğu zaman zulüm ve şiddettir.", "Allah'a tevekkül eden kişiyi, en büyük tehlike içinde bile Allah korur.", "Aklı kullanarak Allah'ı bulmak, İbrâhim'in yolunun bir parçasıdır."]},
    {"id": "meryemdogum", "tur": "sure", "emoji": "🌷", "ad": "Hz. Meryem'in Doğumu ve Adanışı", "kaynak": "Âl-i İmrân, 33-37, 42-44",
     "ozet": [
         "Hz. Meryem'in hikâyesi, daha doğmadan önce verilmiş bir adakla başlar. Âl-i İmrân sûresi, Allah'ın Âdem'i, Nûh'u, İbrâhim ailesini ve İmrân ailesini âlemlere üstün kıldığını bildirir. Bu aile, birbirinden gelen ve birbirini tamamlayan bir soy idi. Allah işiten ve bilendir.",
         "İmrân'ın hanımı şöyle dedi: Rabbim, karnımdaki çocuğu sana adadım, hizmetine ayrılmış olarak. Benden kabul et. Şüphesiz sen işitensin, bilensin. Tefsirlerde bu hanımın adı Hanne olarak geçer. Kur'an ise ona İmrân'ın hanımı der. O dönemde adanan çocuğun ibadet yerinde hizmet etmesi bekleniyordu ve bu, genellikle erkek çocuklar için düşünülürdü.",
         "Çocuğunu doğurunca şöyle dedi: Rabbim, ben onu kız doğurdum. Oysa Allah, onun ne doğurduğunu en iyi bilendi. Ardından şöyle ekledi: Erkek kız gibi değildir. Ben ona Meryem adını verdim. Onu ve soyunu kovulmuş şeytanın şerrinden sana sığındırırım. Bu cümleler Kur'an'da duanın ne kadar içten ve samimi olduğunu gösterir. Anne, beklentisinin dışına çıkan durumu Allah'a sığınarak karşıladı.",
         "Rabbi onu güzel bir kabulle kabul etti ve onu güzel bir bitkiyi yetiştirir gibi yetiştirdi. Hz. Peygamber'in şu sözü bu duanın karşılığını gösterir: Her insan oğlunu, doğduğu zaman şeytan dürter ve çocuk bundan dolayı ağlayarak çığlık atar. Yalnız Meryem ve oğlu bundan müstesnadır. Bu hadis Buhârî ve Müslim'de geçer.",
         "Meryem'in bakımı konusunda Kur'an, Zekeriyyâ'nın ona kefil olduğunu bildirir. Âl-i İmrân 44. ayette, Meryem'in bakımını kimin üstleneceği konusunda kalemlerini atarak kura çektikleri anlatılır. Bu bilgi, Hz. Peygamber'e gayb haberlerinden bir haber olarak bildirilmiştir. Rivayetlere göre bu kura, çekişen kişiler arasında yapılmıştı.",
         "Zekeriyyâ, Meryem'in bulunduğu mihraba her girdiğinde yanında bir rızık görüyordu. Bir gün şöyle sordu: Ey Meryem, bu sana nereden geliyor? Meryem şöyle cevap verdi: O, Allah katındandır. Şüphesiz Allah, dilediğine hesapsız rızık verir. Bu manzara Zekeriyyâ'yı derinden etkiledi. Hemen ardından kendisine bir evlat vermesi için Rabbine dua etti ve Hz. Yahyâ müjdelendi.",
         "Melekler Meryem'e şöyle seslendi: Ey Meryem, Allah seni seçti, seni arındırdı ve seni âlemlerin kadınlarına üstün kıldı. Ey Meryem, Rabbine gönülden itaat et, secde et ve rükû edenlerle birlikte rükû et. Bu hitap, Meryem'in ibadet ve temizlikle yoğrulmuş bir hayat yaşadığını gösterir. Kur'an bu bilgileri bir gayb haberi olarak sunar.",
         "Hz. Peygamber, Meryem'in konumuna şöyle işaret etti: Kadınların en hayırlısı Meryem'dir ve kadınların en hayırlısı Hatice'dir. Bu hadis de Buhârî ve Müslim'de yer alır. Meryem sûresinde ise onun hayatı, ibadet için aileden ayrılıp bir yere çekilmesiyle devam eder. Bu hâl, ileride gelecek büyük imtihanın hazırlığıdır.",
         "Bu kıssanın en çarpıcı yanı, Meryem'in doğumundan önce başlayan ve Allah'ın kabul ettiği bir duayla şekillenen bir hayatın nasıl bir olgunluğa ulaştığını göstermesidir. Meryem büyürken, ibadet yerinde Allah ile baş başa kaldı. Onun hayatındaki bu sakin hazırlık, Âl-i İmrân ve Meryem sûrelerinde anlatılan büyük müjdeye, yani Hz. Îsâ'nın doğumuna bir zemin oluşturur.",
         "Bu kıssa, hiçbir duanın karşılıksız kalmadığını gösterir. Annenin sade ve içten adağı, bir ailenin tarihini ve bir peygamber annesinin hayatını şekillendirdi. İbret, çocuğa kul olma yolunda ilk adımı atan annenin tevazusunda görülür.",
     ],
     "dersler": ["Anne babanın duası, çocuğun hayatını şekillendiren en önemli etkenlerdendir.", "Allah, beklentilerimizin ötesinde bir hayır verebilir; plan O'nundur.", "Çocuğu ve soyunu şeytandan Allah'a sığındırmak, güzel bir dua örneğidir.", "Temizlik ve ibadetle geçen bir hayat, kişiyi Allah katında yüceltir.", "Rızık, Allah'ın dilediği yerden hesapsızca gelir."]},
]


# ---------- Peygamberimizin hayatı (iki kitap) ----------
SIYER = [
    {"id": "mekke", "ad": "Mekke Hayatı", "emoji": "🕋", "alt": "Doğumdan hicrete (571-622)",
     "tanitim": "Peygamberimizin (s.a.v.) doğumundan Medine'ye hicretine kadar geçen Mekke dönemi: çocukluk, gençlik, ilk vahiy, davet ve sabır yılları.",
     "sayfalar": [
         {"baslik": "Arabistan ve Mekke'nin İslâm Öncesi Durumu", "tarih": "Peygamberimizin doğumundan önceki yüzyıllar",
          "metin": [
              "Peygamberimizin hayatını anlatmaya, O’nun doğduğu toprakları tanıyarak başlamak gerekir. Arap Yarımadası; doğusunda Basra Körfezi, batısında Kızıldeniz, güneyinde Hint Okyanusu bulunan, büyük bölümü çöl ve kurak bozkırlardan oluşan geniş bir coğrafyadır. Suyun az, yaşamın zor olduğu bu topraklarda insanlar kabileler hâlinde yaşar, develerini ve koyunlarını otlak ve su aramak için bir yerden bir yere götürürdü. Yarımadanın kuzeyinde zamanın iki büyük gücü olan Bizans ve Sasani devletleri bulunuyordu. Araplar ise büyük ölçüde bu iki devletin dışında, kendi kabile düzenleriyle yaşıyorlardı.",
              "Bu geniş çölün ortasında, iki sıra dağ arasındaki kurak bir vadide Mekke şehri yer alıyordu. Mekke’nin etrafı ekilebilir toprak değildi; fakat şehrin bir üstünlüğü vardı: içinde Kâbe bulunuyordu. Kur’an’ın bildirdiğine göre Kâbe’yi Hz. İbrahim ile oğlu Hz. İsmail yükseltmiş, orayı tek olan Allah’a ibadet yeri kılmışlardı. Yüzyıllar boyunca Araplar Kâbe’yi ziyaret etmiş, onun çevresinde bir saygı ve güven ortamı oluşmuştu. Savaşların bile durduğu haram aylarda Mekke’ye gelen kervanlar rahatça ticaret yapabiliyordu.",
              "Zamanla Mekke’nin yönetimi Kureyş kabilesinin eline geçti. Kureyş’in atalarından Kusay b. Kilâb, Kâbe’nin hizmetlerini düzenledi; hacılara su dağıtma, yemek verme, Kâbe’nin anahtarını tutma ve toplantı evi gibi görevleri paylaştırdı. Kureyşliler ticarette de ileri gittiler. Kur’an’daki Kureyş sûresinde mealen anılan, kışın Yemen’e, yazın Şam’a düzenlenen ticaret yolculukları şehrin zenginliğini artırdı. Mekke böylece hem dinî hem de ticarî bir merkez hâline geldi.",
              "Öte yandan Arapların inancı zamanla bozulmuştu. Hz. İbrahim’in tevhid mirası unutulmuş, Kâbe’nin çevresine ve içine putlar yerleştirilmişti. İnsanlar bu putların kendilerini Allah’a yaklaştıracağını sanıyorlardı. Rivayetlere göre Mekke’de putların en büyüklerinden biri Hübel’di. Toplumda kabile taassubu çok güçlüydü; haklı olsun haksız olsun herkes kendi kabilesini desteklerdi. Zayıflar, köleler, yoksullar ve yetimler korunmasız kalırdı. Bazı kabilelerde kız çocuklarının hayatına son verildiği de bilinir; Kur’an bu cahiliye âdetini şiddetle kınamıştır.",
              "Bununla birlikte karanlığın içinde iyilik de yok değildi. Araplar cömertliğe, misafirperverliğe, verilen sözü tutmaya ve cesarete büyük değer verirdi. Şiir ve hitabet çok gelişmişti; Ukâz gibi panayırlarda şairler yarışır, dil bir sanat hâline gelirdi. Üstelik Arapların arasında putlara tapmayan, Hz. İbrahim’in dinini arayan “hanîf”ler de vardı. Varaka b. Nevfel gibi kişiler bunlar arasında anılır. İşte tarih, böyle bir ortamda, insanlığın son peygamberinin gelişini beklemekteydi.",
          ],
          "ders": "Hayat zor olsa da insanın içinde hakikat arayışı hiç sönmez; karanlık çağlar bile ışığa hazırlanır."},
         {"baslik": "Peygamberimizin Ailesi ve Soyu", "tarih": "Hz. Adnan’dan Abdullah’a; yaklaşık 6. yüzyıl",
          "metin": [
              "Peygamberimiz (s.a.v.), Mekke’nin en saygın ailelerinden biri olan Kureyş kabilesinin Hâşimoğulları koluna mensuptur. Soyu Hz. İsmail’in oğullarından Adnan’a kadar güvenilir biçimde bilinir; Adnan’dan öteye giden soy zinciri ise kesin olmadığı için çoğu âlim tarafından ayrıntıya girilmeden bırakılır. Adnan’ın soyundan gelenler arasında Mudar, Kinâne ve Fihr yer alır; Kureyş adıyla anılan topluluk Fihr’in neslinden kabul edilir.",
              "Bu zincirin önemli halkalarından biri Kusay’dır. Kusay Mekke’nin yönetimini düzene koymuş, ondan sonra oğulları Abdümenâf ve Abdüddâr’ın evlatları arasında görevler paylaşılmıştır. Abdümenâf’ın oğlu Hâşim, Mekke’de cömertliğiyle tanındı. Rivayete göre kıtlık zamanlarında hacılara ve halka yemek verir, ekmeği et suyuna doğrayarak herkese ikram ederdi. Hâşimoğulları adı ondan gelir. Hâşim, ticaret için Şam’a giderken Medine’de Neccâroğulları’ndan Selmâ ile evlendi ve onların oğlu Şeybe dünyaya geldi. Hâşim sonraki bir yolculukta Gazze’de vefat edince çocuk annesinin yanında, Medine’de büyüdü.",
              "Hâşim’in kardeşi Muttalib yeğenini Medine’den alıp Mekke’ye getirdi. Çocuğu terkisine bindirmişti; Mekkeliler onu görünce “Muttalib’in kölesi” sandılar ve ona “Abdülmuttalib” dediler. Şeybe sonradan bu adla meşhur oldu. Abdülmuttalib büyüyünce Mekke’nin ileri gelenlerinden, hacılara su veren ve Kureyş’in saygı duyduğu bir lider oldu. Rivayetlere göre o, Cürhüm kabilesince gömülüp kaybolan Zemzem kuyusunu yeniden buldu ve açtı. Zemzem, Hz. İsmail ile annesi Hz. Hâcer’in kıssasından beri Mekke’nin bereket kaynağıdır.",
              "Abdülmuttalib’in birçok oğlu vardı. Bunlardan Abdullah, Peygamberimizin babasıdır. Güzel ahlakıyla bilinen Abdullah, Mekke’nin Zühre oğulları kolundan Vehb’in kızı Âmine ile evlendi. Rivayetlerde, Abdullah’ın kurban edilmesi hakkındaki adağa dair anlatılar ve ona karşılık yüz deve verilmesi hikâyesi geçer; bu anlatı ayrıntılı olarak tartışıldığından biz onu “rivayete göre” diyerek anmakla yetiniyoruz.",
              "Evlilikten kısa süre sonra Abdullah, Kureyş’in alışılmış ticaret kervanlarıyla Şam tarafına gitti. Dönüşte Medine’ye uğradığında hastalandı ve orada vefat etti. Çoğu kaynağa göre bu, Peygamberimiz doğmadan önceydi. Böylece Âmine genç yaşta eşini kaybetti ve gelecek çocuğunu yalnız başına beklemeye başladı. Bu çocuk, doğmadan yetim kalıyordu; fakat bu yetimliğin ardında, bütün insanlığa rahmet olacak bir peygamberin yetişmesine dair ilahî bir hikmet vardı.",
          ],
          "ders": "Şeref soydan değil, ahlâk ve hizmetten gelir; Hâşimoğulları cömertlik ve güvenle tanınırdı."},
         {"baslik": "Fil Olayı ve Doğum", "tarih": "Fil yılı; yaklaşık 571, Rebîülevvel ayı",
          "metin": [
              "Peygamberimizin dünyaya geldiği yıl, Arap tarihinde “Fil Yılı” diye anılır. Bu ad, o yıl Mekke’de yaşanan olağanüstü bir olaydan gelir. O dönemde Yemen, Hristiyan Habeşlilerin hâkimiyetindeydi ve vali Ebrehe, San’a’da büyük bir kilise yaptırmıştı. Rivayete göre Ebrehe, Arapların hac için Mekke’ye değil, bu kiliseye gelmesini istiyordu. Kaynaklar, bu yüzden büyük bir ordu hazırlayarak Kâbe’yi yıkmaya karar verdiğini anlatır.",
              "Ebrehe’nin ordusunda, o zamana kadar Hicaz’da pek görülmemiş fillerin bulunması Arapları çok etkiledi. Yolda bazı kabileler direnmeye çalıştılarsa da başarılı olamadılar. Ordu Mekke’nin yakınına ulaştığında, Kureyşliler bu güçle savaşamayacaklarını anladılar. Rivayete göre Abdülmuttalib, ordunun ele geçirdiği develerini istemek için Ebrehe ile görüştü. Ebrehe şaşırdı; Abdülmuttalib’in cevabı meşhurdur: “Develerin sahibi benim; Kâbe’nin de bir Sahibi vardır, O onu korur.” Ardından Mekkeliler şehri boşaltıp çevredeki dağlara çekildiler.",
              "Ordu Mekke’ye girmek üzereyken, fil bir yerde durup yürümeyi reddetmiş, o sırada denizden kuş sürüleri çıkmıştır. Kur’an-ı Kerim, Fîl sûresinde bu olayı mealen şöyle özetler: Rabbin fil sahiplerine ne yaptığını görmedin mi? Onların tuzaklarını boşa çıkarmadı mı? Üzerlerine sürü sürü kuşlar gönderdi; bu kuşlar onlara pişmiş çamurdan taşlar atıyordu ve onları yenmiş ekin yaprağı gibi yaptı. Kaynaklarda ordunun dağılıp perişan olduğu, Ebrehe’nin de kısa süre sonra öldüğü anlatılır.",
              "Mekkeliler bu olaydan sonra Kâbe’nin ilahî korumada olduğuna daha güçlü inandılar ve Kureyş’in Arap kabileleri nezdindeki itibarı arttı. Olay öylesine büyük bir iz bıraktı ki Araplar yılları bu olaya göre hesaplamaya başladılar. İşte Peygamberimiz, bu mucizevi koruma yılında, Rebîülevvel ayının on ikinci Pazartesi gününe rastlayan gece veya sabaha doğru Mekke’de dünyaya geldi. Miladî takvimde bu tarih yaklaşık 571 yılına denk gelir; kesin gün konusunda kaynaklarda farklı görüşler vardır.",
              "Babası Abdullah vefat ettiği için küçük Muhammed yetim doğmuştu. Dedesi Abdülmuttalib sevinçle torununu Kâbe’ye götürüp Allah’a şükretti ve ona “Muhammed” adını verdi. Bu ad Araplar arasında nadirdi; “çokça övülen” anlamına gelir. Annesi Âmine ise ona rüyada “Ahmed” adının verileceğinin söylendiğini rivayet eder. İlk günlerde onu kısa bir süre Ebû Leheb’in azatlı cariyesi Süveybe emzirdi. Böylece insanlığa rahmet olarak gönderilen son peygamber, yetim ama Allah’ın himayesinde bir bebek olarak hayata gözlerini açtı.",
          ],
          "ders": "Allah, evini ve kulunu korur; zalimlerin güç gösterisi hak karşısında boşa çıkar."},
         {"baslik": "Süt Annelik ve Yetimlik", "tarih": "Yaklaşık 571-576; Hz. Peygamber 0-5 yaş",
          "metin": [
              "O devirde Mekke eşrafı, çocuklarını sağlıklı büyüsün, temiz Arapça öğrensin diye çöl bölgelerinde yaşayan süt annelere vermeyi adet edinmişti. Peygamberimiz de bu geleneğe uygun olarak Sa’doğulları’ndan Halîme bint Ebî Züeyb’e emanet edildi. Halîme, o yıl kıtlık yaşayan bölgeden diğer kadınlarla birlikte Mekke’ye süt çocuğu aramaya gelmişti. Rivayete göre yetim olduğu için başkaları bu bebeği almak istememiş, Halîme ise boş dönmemek için onu aldı. Sonradan o evin bereketinin arttığını, hayvanlarının süt verdiğini anlatır.",
              "Peygamberimiz yaklaşık beş yaşına kadar Sa’doğulları’nın yaylalarında, açık havada ve çocuklara özgü bir özgürlük içinde büyüdü. Orada hem sağlam bir bünye kazandı hem de Arapçanın en saf lehçelerinden birini öğrendi. Sa’doğulları ona sonraki yıllarda hep sevgi duydular; Halîme’nin çocukları, özellikle Şeymâ ve Abdullah, onun süt kardeşleri oldu. Peygamberimiz Halîme’ye hayatı boyunca saygı gösterdi; sonraki yıllarda onu ziyarete geldiğinde yerinden kalkıp ona ridasını serdiği rivayet edilir.",
              "Bu dönemin en bilinen olaylarından biri, “şakku’s-sadr” yani göğsün yarılması hadisesidir. Müslim’in rivayet ettiği hadise göre Cebrail (a.s.) Peygamberimizi yere yatırıp göğsünü açmış, kalbini çıkararak içinden bir pay ayırmış ve onu zemzemle yıkamış, sonra yerine koymuştur. Çocuklar telaşla Halîme’ye koşup “Muhammed öldürüldü!” demişler, fakat onu rengi atmış hâlde ayakta bulmuşlardı. Enes (r.a.) “Ben o dikiş izini onun göğsünde görürdüm” der. Bu olay, Peygamberimizin küçüklüğünden itibaren ilahî bir hazırlıkla yetiştirildiğinin işareti sayılır. Halîme bu olaydan sonra endişelenerek çocuğu annesine geri getirmiştir.",
              "Mekke’ye dönen küçük Muhammed, annesi Âmine’nin yanında yaşamaya başladı. Âmine, eşinin Medine’deki kabrini ve oradaki akrabalarını ziyaret etmek istedi. Altı yaşındaki oğlunu, bakıcısı Ümmü Eymen’i (Bereke) de yanına alarak Medine’ye gitti. Medine’de, Peygamberimizin dedesi Abdülmuttalib’in annesi Selmâ’nın akrabaları olan Neccâroğulları’nın yanında yaklaşık bir ay kaldılar. Daha sonra Peygamberimiz bu hatıraları ve yaşadığı evi uzun yıllar sonra tanıyıp yâd edecekti.",
              "Dönüş yolunda, Mekke ile Medine arasındaki Ebvâ mevkiinde Âmine hastalandı ve orada vefat etti. Altı yaşındaki Muhammed artık hem babasından hem annesinden yoksun kalmıştı. Ümmü Eymen onu Mekke’ye getirerek dedesi Abdülmuttalib’e teslim etti. Peygamberimiz sonraki yıllarda, Ebvâ’dan geçerken annesinin kabrini ziyaret edip gözyaşı döktüğünü anlatmıştır. Kur’an’da Allah Peygamberimize, “Seni yetim bulup barındırmadı mı?” diye mealen hatırlatır; yetimlik, onun ömür boyu yetimlere merhamet göstermesinin de sebebi oldu.",
          ],
          "ders": "Yetimlik ve yokluk, Allah’ın sevdiği kulu olgunlaştırır; Peygamberimiz yetimleri koruyup gözetmeyi hep öğütlemiştir."},
         {"baslik": "Abdülmuttalib ve Ebû Tâlib'in Himayesi, Bahîrâ", "tarih": "Yaklaşık 576-582; Hz. Peygamber 6-12 yaş",
          "metin": [
              "Annesinin vefatından sonra Peygamberimiz dedesi Abdülmuttalib’in himayesine girdi. Mekke’nin saygın reisi olan yaşlı dede, bu yetim torunu çok sevdi; Kâbe’nin gölgesinde kendisi için serilen minderine, çocuklarının bile oturmasına izin vermediği hâlde torununu oturturdu. Küçük Muhammed böylece, Mekke’nin ileri gelenlerinin meclislerini yakından görme imkânı buldu. Fakat bu sevgi dolu günler uzun sürmedi.",
              "Peygamberimiz sekiz yaşlarındayken Abdülmuttalib vefat etti. Çok yaşlı olduğu rivayet edilir. Ölümünden önce torununun bakımını oğlu Ebû Tâlib’e vasiyet ettiği bildirilir. Ebû Tâlib, Abdullah’ın öz kardeşi olduğu için yeğenine ayrı bir yakınlık duyuyordu. Kalabalık bir ailesi vardı ve geliri bol sayılmazdı; ama küçük Muhammed’i kendi çocuklarından ayırmadı, onu yanından ayırmadan büyüttü. Peygamberimiz de bu dönemde çocukluk çağının sorumluluğunu taşıdı ve Mekke yakınlarında ücret karşılığı koyun güttü. Buhârî’deki hadiste, bütün peygamberlerin çobanlık yaptığı, kendisinin de Mekkelilere ait koyunları birkaç kırat karşılığında güttüğü bildirilir.",
              "Peygamberimiz on iki yaşlarına geldiğinde Ebû Tâlib, Şam’a bir ticaret kervanıyla çıkmaya hazırlandı. Küçük yeğeni de gitmek istedi ve Ebû Tâlib dayanamayıp onu yanına aldı. Kervan Şam topraklarında Busrâ’ya vardığında, rivayetlere göre Bahîrâ adında bir Hristiyan rahibin manastırının yakınında konakladı. Aktarıldığına göre Bahîrâ, kervanın içindeki genç Muhammed’de bazı işaretler görüp Ebû Tâlib’e, onu Yahudilerden ve Bizanslılardan koruması gerektiğini, bu çocuğun ileride büyük bir görev üstleneceğini söyledi.",
              "Bahîrâ olayı, kaynaklarda farklı ayrıntılarla anlatılan bir rivayettir. Hadis âlimleri, özellikle bazı ayrıntılarının sağlamlığı konusunda ihtiyatlı davranmışlardır; Bahîrâ’nın Peygamberimizin geleceğine dair konuşması ve işaretleri, kesin tarihî bilgi olarak değil, “rivayete göre” denerek aktarılması gereken ayrıntılardır. Bilinen şey şudur: Peygamberimiz bu yolculukta ticarî hayatı, farklı toplumları ve Şam yolunu yakından gördü. Ebû Tâlib de onu fazla uzatmadan Mekke’ye geri getirdi.",
              "Bu yıllar, Peygamberimizin karakterinin şekillendiği yıllardı. Putlara hiçbir zaman saygı göstermediği, kötü âdetlerden uzak durduğu, çocukluğundan beri doğru sözlülüğü ve ağırbaşlılığıyla tanındığı kaynaklarda yer alır. Yetimlik ona yalnızlığı, çobanlık sabrı, Ebû Tâlib’in evi ise aile sıcaklığını öğretmişti. Allah, ileride yükleyeceği büyük sorumluluğa onu, böyle sade ve sağlam bir eğitimle hazırlıyordu.",
          ],
          "ders": "Yetim bir çocuğun üzerinde sevgi ve emek varsa, o çocuk büyük işlere hazırlanır; çalışmak ve sabır erdemdir."},
         {"baslik": "Gençlik Yılları: el-Emîn, Hilfü'l-Fudûl ve Ticaret", "tarih": "Yaklaşık 590-595; Hz. Peygamber 20-25 yaş",
          "metin": [
              "Peygamberimiz gençlik çağına geldiğinde, Mekke’de adı “el-Emîn”, yani “güvenilir kişi” olarak yayılmıştı. Kaynaklar, onun hiçbir zaman yalan söylemediğini, emanete ihanet etmediğini, herkese güler yüzlü ve adil davrandığını belirtir. Hatta kavmi anlaşmazlıklarını bile onun hakemliğine bırakmaktan çekinmezdi. Bu isim kimse tarafından verilmiş resmî bir unvan değil, toplumun gönlünden gelen bir takdirdi. Kur’an da daha sonra onun ahlakını “Sen elbette büyük bir ahlak üzerindesin” diye mealen över.",
              "Bu yıllarda Mekke’nin sakin hayatını sarsan Ficâr Savaşları yaşandı. Haram aylarda yapılan bu savaş Kureyş ile Hevâzin kabilesi arasında cereyan etti ve haram ayların çiğnenmesi yüzünden “günahlı savaş” anlamına gelen “Ficâr” adını aldı. Peygamberimiz yaklaşık yirmi yaşında, amcalarının yanında bulundu; kaynaklara göre ok toplayıp amcalarına verdi, fakat savaşmadı. Haksız yere kan akıtılmasının toplumda nasıl acı izler bıraktığını burada gördü.",
              "Bu savaşın ardından, Mekke’de zulme uğrayanların haklarını koruma düşüncesi güçlendi. Hâşimoğulları, Zühreoğulları ve Teym gibi bazı kollar, Abdullah b. Cüd’ân’ın evinde toplanarak bir antlaşma yaptılar; Mekke’ye gelen yabancı da olsa, yerli de olsa, zulme uğrayanın yanında duracaklarına, hakkı sahibine ulaştırıncaya kadar mazlumun yanında olacaklarına söz verdiler. Bu antlaşmaya “Hilfü’l-Fudûl”, yani “Erdemliler Antlaşması” dendi. Peygamberimiz sonraki yıllarda peygamber olduktan sonra bile bu antlaşmayı hatırlayıp, onun için verilecek çağrıya cevap vereceğini söylemiştir; “Kızıl develere değişmem” dediği rivayet edilir.",
              "Peygamberimiz ayrıca ticaretle de uğraştı. Ekonomik olarak zayıf olan ailesine yük olmak istemediği için, çalışmaya ve kazanmaya önem verdi. Ticaretteki dürüstlüğü, sözünde durması ve mal sattığı kişiyi aldatmaması sebebiyle şöhreti genişledi. Onunla ortak çalışan kimseler, hesabının hep açık ve doğru olduğunu söylemişlerdir.",
              "Bu şöhret, Mekke’nin zengin ve saygın kadınlarından Hatice’nin kulağına gitti. Hatice, ticaret sermayesini güvenilir kişilere verip kâr payı karşılığında çalıştırırdı. Peygamberimizin ün yapmış dürüstlüğünü duyunca, ona Şam’a ticaret kervanı götürme teklifinde bulundu. Böylece Peygamberimiz hayatının önemli bir dönüm noktasına, Hz. Hatice ile yollarının kesiştiği güne yaklaşmış oluyordu.",
          ],
          "ders": "Dürüstlük, bir insanın en büyük sermayesidir; güven kazanmak, bütün başarıların temelidir."},
         {"baslik": "Hz. Hatice ile Evlilik ve Aile Hayatı", "tarih": "Yaklaşık 595; Hz. Peygamber 25 yaşında",
          "metin": [
              "Hz. Hatice bint Huveylid, Kureyş’in Esed oğulları kolundan, hem soyu hem ahlakı bakımından saygın bir hanımdı. Daha önce iki evlilik yapmış ve dul kalmıştı. Ticareti çok iyi yönetir, mallarını güvendiği kişilerle Şam’a gönderirdi. Temiz ahlakı sebebiyle Mekke’de ona “Tâhire” (temiz, arı) denirdi. Peygamberimizin güvenilirliğini duyunca ona mallarını götürmesini teklif etti ve daha önce verdiğinden fazla bir pay önerdi. Peygamberimiz teklifi kabul etti ve Hatice’nin kölesi Meysere ile birlikte Şam’a gitti.",
              "Yolculuk çok kârlı geçti. Dönüşte Meysere, yolculuk boyunca Peygamberimizde gördüğü edep, dürüstlük ve güzel ahlakı Hatice’ye anlattı. Bu anlatılanlar ve Peygamberimizin ticarî başarısı, Hatice’nin onun hakkındaki iyi düşüncesini daha da güçlendirdi. Rivayete göre Hatice, arkadaşı Nefîse bint Münye aracılığıyla evlilik teklifini Peygamberimize iletti. Peygamberimiz bu durumu amcalarına açtı.",
              "Evlilik, Ebû Tâlib’in de aralarında bulunduğu Hâşimoğulları’nın hazır olduğu bir törenle gerçekleşti. Rivayete göre Peygamberimiz yaklaşık yirmi beş, Hatice ise daha yaşlıydı; Hatice’nin yaşı konusunda, kırk yaşında olduğu rivayet edilmekle birlikte, kaynaklarda başka sayılar da geçtiğinden kesin bir sayı vermek doğru olmaz. Mehir olarak yirmi deve verildiği rivayet edilir. Bu evlilik, Peygamberimizin hayatında hem manevi hem maddi bir destek oldu.",
              "Peygamberimiz ile Hz. Hatice’nin birçok çocuğu oldu. Oğulları Kâsım ve Abdullah (Tâhir ve Tayyib adlarıyla da anılır) küçük yaşta vefat etti. Kızları ise Zeynep, Rukiyye, Ümmü Gülsüm ve Fâtıma’dır. Bu çocuklardan sadece Hz. Fâtıma Peygamberimizden sonra yaşamıştır; diğer kızları Peygamberimizin hayatında vefat etmişlerdir. Peygamberimiz çocuklarını çok severdi; sonraki yıllarda torunlarına gösterdiği şefkat, aile içindeki yumuşak huyunun bir göstergesidir.",
              "Bu evde ayrıca Peygamberimizin yanında yetişen iki genç vardı. Hatice’nin kölesi olan Zeyd b. Hârise, Hatice tarafından Peygamberimize bağışlanmış, Peygamberimiz onu azat ederek evlat edinmişti. Ebû Tâlib’in oğlu Ali ise, bir kıtlık döneminde Peygamberimizin evine alınmış ve orada büyümüştü. Hz. Hatice, Peygamberimiz peygamberlik görevini alınca en yakın dayanağı olacak, onun için malını ve kalbini bütün samimiyetiyle ortaya koyacaktı. Peygamberimiz de onu ömrü boyunca vefayla andı.",
          ],
          "ders": "Güzel bir evlilik, karşılıklı güven, saygı ve destek üzerine kurulur; vefa, en değerli erdemlerdendir."},
         {"baslik": "Kâbe'nin Yenilenmesi ve Hakemlik", "tarih": "Yaklaşık 605; Hz. Peygamber 35 yaşında",
          "metin": [
              "Peygamberimiz otuz beş yaşlarındayken Mekke’de büyük bir sel oldu. Su, Kâbe’nin içine kadar girdi ve zaten eski olan binanın duvarlarında çatlaklar oluştu. Kâbe’nin boyu o zamana kadar kısa tutulmuştu, çatısı yoktu ve hırsızlar tarafından hazinesinin çalındığı da anlatılır. Kureyş onu yeniden yapmaya karar verdi, fakat kutsal bir yapıyı yıkmaktan da çekiniyordu.",
              "Kâbe’yi yıkmaya ilk cesaret eden Velîd b. Mugîre oldu. Önce Allah’a “Rabbimiz, biz hayır istiyoruz” diyerek dua etti ve duvarın bir köşesini yıktı. Halk o gece bekledi; başına bir şey gelmediğini görünce ertesi gün hep birlikte yıkıma devam ettiler. Rivayete göre yapı malzemesi olarak, Cidde limanında karaya oturmuş bir geminin ahşabı kullanıldı ve Bakûm adlı bir marangozdan faydalanıldı. Kureyş kabileleri inşaatı aralarında paylaştı ve helal kazançla yapmaya karar verdiler; bu yüzden gerekli para yetmeyince Kâbe’nin kuzey tarafındaki küçük bir bölüm (Hıcr, Hatîm) dışarıda kaldı.",
              "İş, Hacerü’l-Esved’i yerine koyma noktasına geldiğinde büyük bir anlaşmazlık çıktı. Her kabile bu şerefli işi kendisi yapmak istiyordu. Tartışma o kadar büyüdü ki kılıçlar çekilecek, kan dökülecek noktaya gelindi. Rivayetlere göre günlerce süren bu gerginlik sonunda Mekke’nin en yaşlısı olan Ebû Ümeyye b. Mugîre, ilk olarak mescide kim girerse onun hakem olması önerisini getirdi.",
              "Herkes kapıya baktı ve ilk giren kişi Muhammed el-Emîn oldu. Onu görünce “İşte el-Emîn! Ona razıyız!” dediler. Peygamberimiz durumu dinledikten sonra bir elbise getirtti, Hacerü’l-Esved’i kendi eliyle onun üzerine koydu ve her kabile reisinin kumaşın bir ucundan tutup taşı birlikte kaldırmasını istedi. Taş yerine gelince, onu kendi eliyle yerleştirdi. Böylece herkes onurlandırılmış, kan dökülmesi önlenmişti.",
              "Bu olay, Peygamberimizin peygamberlikten önce de toplum içindeki yerini ve aklının üstünlüğünü gösterir. Aynı zamanda iyi bir liderin, kendisine ait bir üstünlük aramadan herkesi ortak payda etrafında buluşturan kişi olduğunu öğretir. Peygamberimiz henüz peygamber olmamıştı; ama Mekke halkı onun adaletine ve güvenilirliğine zaten şahitti.",
          ],
          "ders": "Akıllıca bir çözüm, kavgayı birliğe çevirir; adalet herkesi memnun eder."},
         {"baslik": "Hira'da Tefekkür ve İlk Vahiy", "tarih": "Yaklaşık 610; Hz. Peygamber 40 yaşında, Ramazan ayı",
          "metin": [
              "Peygamberimiz kırk yaşına yaklaşırken, içinde bir tefekkür ve yalnızlık isteği büyümüştü. Mekke’nin gürültüsünden, putperestliğin ve haksızlığın ortamından uzaklaşıp Nûr Dağı’ndaki Hira Mağarası’na çekilmeye başladı. Bu mağara küçüktü; Kâbe’ye bakılabiliyordu. Orada günlerce, bazen Hatice’nin hazırladığı azıkla, Allah’ı düşünür, yaratılışı tefekkür ederdi. Hz. Âişe’nin Buhârî’de geçen anlatımına göre, vahyin başlangıcı uykuda gördüğü sâdık rüyalardı; gördüğü her rüya sabahın aydınlığı gibi aynen çıkardı.",
              "Bir Ramazan gecesi Hira’da iken melek Cebrail (a.s.) geldi ve ona “Oku!” dedi. Peygamberimiz “Ben okuma bilmem” diye cevap verdi. Melek onu sıkıp bıraktı ve tekrar “Oku!” dedi; yine aynı cevabı alınca bir kez daha sıkıp bıraktı. Üçüncüde şu âyetleri okudu; mealen: “Yaratan Rabbinin adıyla oku! O, insanı bir alaktan yarattı. Oku! Rabbin en büyük kerem sahibidir; O, kalemle öğretti, insana bilmediğini öğretti.” Bunlar, Alak sûresinin ilk âyetleridir ve Kur’an’ın ilk inen âyetleri olarak kabul edilir.",
              "Peygamberimiz heyecan ve korkuyla mağaradan çıkıp evine döndü, titreyerek Hatice’ye “Beni örtün, beni örtün!” dedi. Yaşadığı şeyi anlatıp “Kendimden korkuyorum” diye ekledi. Hz. Hatice onu yatıştırdı ve Buhârî’de geçen şu sözü söyledi: “Hayır, Allah’a yemin olsun ki Allah seni asla utandırmaz. Çünkü sen akrabayı gözetirsin, doğru konuşursun, yükü ağır olanın yükünü taşırsın, yoksula verirsin, misafiri ağırlarsın, hak yolunda gelen musibetlere yardım edersin.” Bu söz, Peygamberimizin peygamberlikten önceki karakterinin de bir özeti sayılır.",
              "Hatice, Peygamberimizi amcasının oğlu Varaka b. Nevfel’e götürdü. Varaka Hristiyanlığı seçmiş, Tevrat ve İncil’i bilen yaşlı biriydi. Anlatılanları dinleyince, bunun Allah’ın Hz. Musa’ya gönderdiği Nâmûs’un (Cebrail) gelişi olduğunu söyledi. Kavminin onu yurdundan çıkaracağını da ekledi. Peygamberimiz şaşırarak “Onlar beni çıkaracaklar mı?” diye sordu. Varaka, öncesinde peygamberlerin hepsinin benzer şekilde düşmanlıkla karşılaştığını söyledi. Bu görüşmeden kısa süre sonra Varaka vefat etti.",
              "Böylece İslam’ın ilk günü, kırk yaşındaki bir insanın, büyük bir sorumluluğu üstlendiği sakin bir Ramazan gecesinde doğmuş oldu. İlk emir “oku” idi; yani bilgi, öğrenmek ve düşünmek. Bu ilk âyetler, İslam’ın ilim ve akılla kurulan bir din olduğunu daha en başta gösterir. Peygamberimiz o geceyi yalnızca kendi şahsına verilmiş bir ihsan olarak değil, bütün insanlığa yönelik bir davetin başlangıcı olarak yaşamıştı.",
          ],
          "ders": "İlk emir “oku” oldu; ilim ve düşünce, Allah’a giden yolun başlangıcıdır."},
         {"baslik": "Vahyin Ara Vermesi ve İlk Müslümanlar", "tarih": "Yaklaşık 610-613; ilk yıllar",
          "metin": [
              "İlk vahiyden sonra bir süre vahiy gelmedi; bu döneme “fetret” denir. Fetretin süresi hakkında rivayetler farklıdır; kimi birkaç gün, kimi daha uzun bir süre der. Peygamberimiz bu zamanda üzüntü ve bekleyişle geçirdi. Buhârî’deki rivayete göre bir gün yürürken gökten bir ses duydu, başını kaldırınca Hira’da gelen melek Cebrail’i gökle yer arasında bir kürsü üzerinde gördü. Korkarak eve döndü ve yine “Beni örtün” dedi.",
              "Bunun üzerine Müddessir sûresinin ilk âyetleri indi. Meal olarak: “Ey örtüsüne bürünen! Kalk da uyar! Rabbini büyük tanı! Elbiseni temiz tut! Kötülüğü terk et!” Böylece Peygamberimize artık insanları uyarma ve Allah’ın birliğine davet etme görevi verilmiş oldu. O günden sonra vahiy aralıksız devam etti. Duhâ sûresi de, vahyin kesildiği zamanlarda üzülen Peygamberimizi teselli eder; mealen Rabbinin seni terk etmediğini, sana darılmadığını, ahiretin senin için dünyadan daha hayırlı olduğunu bildirir.",
              "Peygamberimizin davetine ilk karşılık veren, eşi Hz. Hatice oldu. O, kadınlardan ilk iman eden kişi sayılır ve ömrü boyunca Peygamberimizin en büyük destekçisi oldu. Erkeklerden ve çocuklardan ise ilk Müslüman olanlar arasında Hz. Ali, Peygamberimizin azatlı kölesi ve evlatlığı Zeyd b. Hârise ve en yakın arkadaşı Hz. Ebû Bekir anılır. Hz. Ali’nin o sırada çocuk yaşta olduğu rivayet edilir. İlk Müslümanların sırasına dair kaynaklarda farklı görüşler vardır; bu yüzden hepsi “ilk Müslümanlar” olarak anılır.",
              "Hz. Ebû Bekir, Mekke’de saygın ve sevilen bir tüccardı. İman ettikten sonra tanıdığı kişilere sessizce İslam’ı anlattı. Onun çağrısıyla Hz. Osman, Hz. Zübeyr, Abdurrahman b. Avf, Sa’d b. Ebî Vakkās ve Talha b. Ubeydullah gibi daha sonra büyük sahabe olacak kişiler Müslüman oldular. Bilâl-i Habeşî, Ammâr b. Yâsir ve ailesi gibi toplumun zayıf kabul edilen kesimlerinden insanlar da ilk günlerde İslam’a girdiler.",
              "Bu ilk Müslümanlar, aralarında farklı kabileler, farklı yaş ve farklı ekonomik durumdan insanlar bulunan küçük bir topluluktu. Onları birleştiren şey ise tek bir Allah’a iman, ahirete inanç ve Peygamberimize bağlılıktı. Yeni inanç, Mekke’nin eski düzeninde yer alan kabile üstünlüğü ve zenginlik gururunu reddediyordu. Bu yüzden zamanla büyük bir sınavla karşılaşacaklardı; ama şimdilik iman gönüllerde sessizce kök salıyordu.",
          ],
          "ders": "Zorluklar sonunda yardım gelir; iman, bir kişinin kalbinden başlayıp bir topluluğa dönüşür."},
         {"baslik": "Gizli Davet Dönemi ve Dârü'l-Erkam", "tarih": "Yaklaşık 610-613; üç yıl kadar",
          "metin": [
              "İlk üç yıl kadar Peygamberimiz davetini gizlice sürdürdü. Bu, korkudan değil, hikmetten kaynaklanan bir tedbirdi: Mekke’nin köklü putperest düzeni içinde yeni bir inancı açıktan anlatmak büyük bir karşı çıkışla karşılaşabilirdi. Peygamberimiz önce en yakınlarına ve güvendiği kişilere İslam’ı anlattı. Müslümanlar namaz vakitlerinde Mekke’nin dışındaki vadilere ve dağ geçitlerine çekilir, gizlice ibadet ederlerdi. Rivayete göre bir defasında Peygamberimiz ve Hz. Ali namaz kılarken Ebû Tâlib onları gördü ve onlara dokunmadı.",
              "Bu dönemde Müslümanların toplanıp Peygamberimizden Kur’an öğrenebilecekleri güvenli bir merkez gerekiyordu. Bunun için Safa Tepesi yakınındaki, Erkam b. Ebi’l-Erkam’ın evi seçildi. Bu ev “Dârü’l-Erkam” (Erkam’ın evi) olarak tanınır. Erkam, Kureyş’in Mahzûm kolundan genç bir sahabeydi; evi Mekke’nin ortasında, Safa’ya yakın olması bakımından gözden uzak ve elverişliydi. Peygamberimiz burada sahabeye Kur’an okur, onlara dinin esaslarını öğretir, birlikte ibadet ederdi.",
              "Dârü’l-Erkam’da Peygamberimizin ders verdiği ilk topluluk arasında Hz. Ebû Bekir, Hz. Ali, Zeyd b. Hârise, Hz. Osman, Hz. Zübeyr, Hz. Talha, Abdurrahman b. Avf, Sa’d b. Ebî Vakkās, Ebû Ubeyde b. Cerrâh, Mus’ab b. Umeyr, Habbâb b. Eret ve başka sahabeler vardı. Bazı kaynaklarda kırk kişiye ulaşıldığı anlatılır; fakat kesin sayı için kaynaklar ihtiyatla okunmalıdır. Bu küçük topluluk, ilahî vahyin eğitimiyle kendini yetiştirdi; zamanla İslam’ı dünyaya taşıyacak bir kadro olgunlaştı.",
              "Bu dönemin en önemli yönlerinden biri, yetişmenin acelesizliğiydi. Peygamberimiz, insanları zorla değil, gönüllerini kazanarak ve onlara Kur’an’ı öğreterek yetiştirdi. Sahabe, aralarındaki dayanışma ve kardeşlik bağıyla birbirine kenetlendi. Kur’an’ın ayetleri, onların kalbini terbiye etti; her biri bir insan yetiştirme okulu gibi işleyen bu mütevazı evde şekillendi.",
              "Üç yıl kadar sonra, Allah’ın emriyle gizli dönem sona erdi. “Önce en yakın akrabanı uyar” anlamındaki Şuarâ sûresi 214. âyet geldi ve Peygamberimiz artık davetini açıktan yapmakla görevlendirildi. Bu, sabırla yetişmiş küçük topluluğun, bütün Mekke’ye ve ondan öteye yayılacak büyük bir davetin ilk safı olduğunun işaretiydi.",
          ],
          "ders": "Büyük işler sabırla, hazırlıkla ve ilimle başlar; sessiz bir eğitim, güçlü bir geleceği kurar."},
         {"baslik": "Açık Davet: Safâ Tepesi", "tarih": "Nübüvetin 3. yılı civarı (yaklaşık 613)",
          "metin": [
              "Üç yıl kadar süren gizli davet döneminde Hz. Muhammed'in (s.a.v.) etrafında küçük ama sağlam bir topluluk oluşmuştu. Hz. Hatice, Hz. Ali, Hz. Zeyd, Hz. Ebû Bekir ve onun vesilesiyle Müslüman olanlar, Erkam b. Ebi'l-Erkam'ın evinde bir araya geliyor, Kur'an öğreniyor ve ibadetlerini sakin bir biçimde yerine getiriyorlardı. Sonra Allah'ın emri geldi: artık davetin sesi daha geniş bir çevreye ulaşmalıydı.",
              "İlk adım, en yakın çevreden başladı. Şuarâ sûresinde mealen, \"Önce en yakın akrabanı uyar\" buyruluyordu. Rivayete göre Peygamberimiz (s.a.v.) Abdülmuttalib oğullarını bir yemeğe çağırdı ve onlara Allah'ın birliğini ve kendisine verilen görevi anlattı. Bu görüşmenin ayrıntıları kaynaklarda farklı aktarılır; kesin olan, davetin önce aile çevresine ulaştırılmak istenmesi ve bu çağrıya hemen olumlu cevap verilmemesidir.",
              "Ardından Hicr sûresindeki, mealen, \"Sana emredileni açıkça söyle ve müşriklere aldırış etme\" emri uyarınca halka açık bir çağrı yapılması gerekti. Buhârî ve Müslim'in naklettiğine göre Peygamberimiz (s.a.v.) Safâ tepesine çıktı ve Arapların, tehlike haberi vermek için kullandığı bir seslenişle Kureyş'in kabilelerini adım adım çağırdı. İnsanlar toplandı; gelemeyen biri varsa yerine adamını gönderdi.",
              "Hz. Muhammed (s.a.v.) onlara şöyle sordu: \"Şu dağın ardında bir düşman atlısı var, size baskın yapmak üzere desem bana inanır mıydınız?\" Hepsi \"Evet; sende hiçbir zaman yalan görmedik\" diye cevap verdi. Çünkü yıllardır \"el-Emîn\", yani güvenilir kişi olarak tanınıyordu. Bunun üzerine şöyle devam etti: \"O hâlde ben, önünüzde duran çetin bir azaba karşı sizi uyarıyorum.\"",
              "Orada bulunanlardan amcası Ebû Leheb sert bir tepki gösterdi ve \"Elin kurusun, bizi bunun için mi topladın?\" dedi. Bu olaydan sonra Tebbet sûresinin indiği rivayet edilir; sûrede Ebû Leheb'in bu tutumunun boşa çıkacağı bildirilir. Toplantı dağıldı; ama artık Mekke'de kimse bu çağrıyı duymamış gibi davranamazdı. Gizli dönem sona ermiş, insanları tek olan Allah'a çağıran ses şehrin meydanlarına çıkmıştı.",
              "Safâ'daki çağrı, davetin ne kadar zor bir yol olduğunu da gösteriyordu. Peygamberimiz (s.a.v.) ne akrabalık bağlarını ne de dürüstlüğüyle kazandığı itibarı bir menfaat için kullandı; yalnızca hakikati, bütün açıklığıyla ortaya koydu. Bundan sonra hem Mekke'de hem de hac için gelen kabilelerin arasında bu çağrıyı sürdürecekti.",
          ],
          "ders": "Hakikati söylemek, güvenilir bir hayatın üzerine kurulduğunda sözün en güçlü dayanağı olur."},
         {"baslik": "Kureyş'in Tepkisi ve Müslümanlara İşkenceler", "tarih": "Nübüvetin 4. yılından itibaren",
          "metin": [
              "Açık davetin ilk tepkisi alaydı. Kureyş, Hz. Muhammed'e (s.a.v.) hem \"mecnun\" hem \"sihirbaz\" gibi sözlerle saldırdı; çünkü onun söylediği şeyleri çürütecek bir delilleri yoktu. Peygamberimiz'in dürüstlüğü yıllardır herkesçe bilindiği için, doğrudan yalancılıkla suçlamak kolay değildi. Bu yüzden Kureyş, onun etkisini azaltmak için başka yollar aradı.",
              "Mekke'nin ileri gelenlerinin çoğu, Kâbe'nin hizmetlerinden ve putlara dayalı ticaretten elde edilen konumlarını kaybetmekten çekiniyordu. Ebû Cehil, Ebû Leheb, Ukbe b. Ebî Muayt, Ümeyye b. Halef gibi isimler muhalefetin başını çekti. Başta alay, sonra baskı, sonra da fiilî saldırı geldi. Rivayete göre Peygamberimiz (s.a.v.) Kâbe'de namaz kılarken üzerine pislik atıldığı, hatta Ukbe'nin boynuna elbise dolayıp sıktığı olmuştur. Buhârî'nin aktardığına göre Hz. Ebû Bekir araya girerek, \"Rabbim Allah'tır dediği için bir adamı mı öldürüyorsunuz?\" diye seslenmiştir.",
              "Peygamberimiz'e korumasını Hz. Ebû Tâlib sürdürdüğü için Kureyş ona doğrudan zarar vermekten çekinirdi. Fakat himayesi olmayan Müslümanlar, özellikle köleler ve zayıf düşenler çok ağır işkencelere uğradı. Habeşli Hz. Bilâl, Ümeyye b. Halef tarafından öğle sıcağında Mekke'nin yakıcı kumları üzerine yatırılıyor, göğsüne ağır bir taş konuyor; o ise \"Ehad, Ehad\", yani \"Allah birdir\" demeyi sürdürüyordu. Hz. Ebû Bekir onu satın alıp azat etti.",
              "Hz. Yâsir ve eşi Hz. Sümeyye ile oğulları Hz. Ammâr da işkenceye uğrayan aileler arasındaydı. Siyer kaynaklarına göre Hz. Sümeyye, Ebû Cehil'in saldırısıyla şehit düştü ve İslâm'da ilk şehit kabul edilir; Hz. Yâsir de bu sıkıntılar sırasında vefat etti. Peygamberimiz (s.a.v.) bu aileye uğradığında, mealen, \"Sabredin ey Yâsir ailesi, size vaat edilen yer cennettir\" diyerek onları teselli ettiği rivayet edilir.",
              "Hz. Habbâb b. Eret de demirciydi; efendisinin ateşte ezmesine rağmen imanından vazgeçmedi. Bu müminlerin hiçbirini, sahip oldukları bir mevki ya da servet taşımıyordu; yalnızca \"Rabbimiz Allah'tır\" demişlerdi. Kur'an, inananların böyle sınavlardan geçeceğini hatırlatır; Ankebût sûresinde mealen, insanların \"inandık\" demekle bırakılacaklarını sanmaması gerektiği, sınanacakları bildirilir.",
              "Peygamberimiz (s.a.v.) ashabına işkenceler karşısında sabretmelerini tavsiye ediyor, intikam yerine dua ve dayanışma yolunu öğretiyordu. Bu sıkıntılı yıllar, Mekke'deki küçük topluluğu birbirine daha da bağladı; inanç, kâğıt üstünde değil, bedel ödenerek yaşandı. Bu bedel, ileride Habeşistan ve Medine'ye uzanan yolculuğun da başlangıcı olacaktı.",
          ],
          "ders": "İman, kolay günlerde değil, zor günlerde sabırla ve vazgeçmeden korunduğunda değer kazanır."},
         {"baslik": "Habeşistan'a Hicretler", "tarih": "Nübüvetin 5. yılı (yaklaşık 615)",
          "metin": [
              "Mekke'deki baskı dayanılmaz hâle gelince Peygamberimiz (s.a.v.), ashabına bir çıkış yolu gösterdi. Rivayete göre şöyle buyurdu: \"Habeşistan'a gitseniz iyi olur; orada kimseye zulmedilmeyen bir hükümdar vardır. Allah sizin için bir kurtuluş yolu açıncaya kadar orada kalın.\" Habeşistan'ın Hristiyan hükümdarı Necâşî, adaletiyle ünlüydü; Kureyş'in ticaret yolları da Habeşistan'a uzandığı için oradaki durum biliniyordu.",
              "İlk hicret, nübüvetin beşinci yılında, Recep ayında gerçekleşti. Kaynaklara göre ilk grupta on bir veya on iki erkek ile dört veya beş kadın vardı. Aralarında Hz. Osman ile Peygamberimiz'in kızı Hz. Rukiyye de bulunuyordu. Hz. Osman'la ilgili olarak Peygamberimiz'in, mealen, \"Hz. İbrahim ile Hz. Lût'tan sonra ailesiyle birlikte Allah yolunda hicret eden ilk kişi\" olduğunu söylediği aktarılır. Grup gizlice yola çıktı ve Habeşistan'da güvenle karşılandı.",
              "Sonraki yıllarda ikinci bir hicret oldu ve Habeşistan'a giden Müslümanların sayısı yaklaşık seksen üç erkek ile bir miktar kadına ulaştı; sayılar rivayetlerde değişir. Bu grubun başında Peygamberimiz'in amcası oğlu Hz. Câfer b. Ebî Tâlib bulunuyordu. Müslümanlar orada dinlerini serbestçe yaşayabildiler ve bu durum Kureyş'i rahatsız etti.",
              "Kureyş, Amr b. Âs ile Abdullah b. Ebî Rebîa'yı değerli hediyelerle Necâşî'nin sarayına gönderdi. Amaç, Müslümanların geri verilmesini sağlamaktı. Elçiler, Müslümanların atalarının dinini bırakıp yeni bir din getirdiğini söyleyerek onları kötülediler. Necâşî ise iki tarafı dinlemeden karar vermeyi reddetti ve Müslümanları saraya çağırdı.",
              "Müslümanlar adına konuşan Hz. Câfer, cahiliye döneminin hâlini anlattı: put taparlığı, haksızlık, akrabalık bağlarını koparma. Sonra Peygamberimiz'in doğruluğunu, emaneti koruyuşunu, onlara namazı, doğruluğu, merhameti ve yardımlaşmayı öğrettiğini söyledi. Necâşî, getirilen vahiyden bir bölüm okunmasını istedi; Hz. Câfer, Meryem sûresinin baş kısmını okudu. Rivayete göre Necâşî ve yanındaki din adamları gözyaşlarına boğuldu ve Necâşî, \"Bu ve Hz. İsa'nın getirdiği, aynı kandilden çıkmıştır\" dedi.",
              "Necâşî, Kureyş'in elçilerini hediyeleriyle geri çevirdi ve Müslümanların himayesini sürdürdü. Habeşistan hicreti, Müslümanların ilk defa başka bir ülkede güvenli bir yurt bulmasıydı ve ileride Medine'ye yapılacak hicrete giden yolda önemli bir tecrübe oldu. Hz. Câfer, yıllar sonra Medine'ye dönerek Hayber'in fethi sırasında Peygamberimiz'e kavuşacaktı.",
          ],
          "ders": "Bir yerde zulüm varsa, vatanını terk etmek bile imanı korumanın meşru ve onurlu bir yolu olabilir."},
         {"baslik": "Hz. Hamza ve Hz. Ömer'in Müslüman Olması", "tarih": "Nübüvetin 6. yılı (yaklaşık 615-616)",
          "metin": [
              "Müslümanların sayısı azken ve Mekke'de baskı sürerken, iki büyük şahsiyetin Müslüman olması topluluğun hâlini değiştirdi: Hz. Hamza ve Hz. Ömer. İkisi de Kureyş'in güçlü, itibarlı ve cesur kişileriydi; kaynaklar, bu iki katılımın Müslümanlara ciddi bir moral ve dayanak kazandırdığını belirtir.",
              "Hz. Hamza, Peygamberimiz'in amcası ve süt kardeşiydi; avcılığa düşkün, yiğit biriydi. İbn İshak'ın aktardığına göre Ebû Cehil bir gün Safâ'da Peygamberimiz'e hakaret etmiş, o ise cevap vermemişti. Hz. Hamza avdan dönerken bu olayı bir kadından öğrendi. Doğruca Kâbe'ye gitti, Ebû Cehil'e yayıyla vurdu ve \"Sen ona sövüyorsun, ben de onun dinindeyim, gücün yetiyorsa bana karşılık ver\" dedi. Başlangıçta bu bir kabile gururu ve yakınlık duygusuydu; ancak kısa süre içinde Hz. Hamza gerçekten iman etti ve ölünceye kadar İslâm'ın en yiğit savunucularından biri oldu. Uhud'da şehit düştüğünde Peygamberimiz ona \"Şehitlerin efendisi\" demişti.",
              "Hz. Ömer b. Hattâb ise başlangıçta Müslümanlara sert davranan biriydi. Rivayetler onun Müslümanlara karşı çok sert olduğunu bildirir. Tirmizî ve Ahmed b. Hanbel'de geçen bir rivayete göre Peygamberimiz, \"Allah'ım, İslâm'ı Ömer b. Hattâb ile ya da Ebû Cehil b. Hişâm ile güçlendir\" diye dua etmiştir. Duanın Hz. Ömer hakkında kabul olduğu anlaşılmıştır.",
              "İbn İshak ve diğer kaynaklarda anlatılan meşhur rivayete göre Hz. Ömer, Peygamberimiz'e karşı bir karar vermek üzere evden çıkmıştı. Yolda kız kardeşi Fâtıma ve eşi Saîd'in Müslüman olduğunu öğrendi. Evlerine gittiğinde Hz. Habbâb onlara Kur'an öğretiyordu. Hz. Ömer öfkelenip kız kardeşine vurdu, fakat onun kararlılığı karşısında sakinleşti ve okunan sahifeleri görmek istedi. Tâhâ sûresinin başındaki âyetleri okuyunca etkilendi ve Peygamberimiz'in bulunduğu eve giderek Müslüman oldu. Bu anlatının ayrıntılarında rivayet farkları bulunur.",
              "Hz. Ömer'in Müslümanlığı gizli kalmadı. Abdullah b. Mes'ûd, \"Ömer'in Müslüman oluşuna kadar Kâbe'de namaz kılamıyorduk\" demiştir (Buhârî). Ömer'in cesaretiyle Müslümanlar Kâbe'de açıkça ibadet etmeye başladı. Bu, her şeyin kolaylaştığı anlamına gelmiyordu; ama cemaat artık kendini daha güvende hissediyordu.",
              "Bu iki Müslümanlık, Kur'an'ın ve Peygamberimiz'in güzel ahlakının insanın kalbini değiştirdiğini gösterir. Bir zamanlar şiddetle karşı çıkan insanlar, hakikati görünce kendilerini bütünüyle ona vermiştir; ileride Hz. Ömer, Müslüman toplumun ikinci halifesi olacaktı.",
          ],
          "ders": "Hakikat kalbe dokunduğunda en sert görünen insanlar bile en samimi dostlara dönüşebilir."},
         {"baslik": "Kureyş'in Teklifleri ve Mekke Döneminde İnen Vahiy", "tarih": "Nübüvetin 6-7. yılları",
          "metin": [
              "Müslümanların sayısı arttıkça Kureyş'in telaşı da büyüdü. Baskı ve işkence yolu sonuç vermemiş, Habeşistan'a gidenler güvenli bir yer bulmuş, Hz. Hamza ve Hz. Ömer'in Müslüman olması da topluluğu güçlendirmişti. Bu yüzden Kureyş, bu kez pazarlık yoluna başvurdu.",
              "İbn İshak'ın aktardığı bir rivayete göre Kureyş'in ileri gelenlerinden Utbe b. Rebîa, Peygamberimiz'in yanına geldi ve şöyle bir teklifte bulundu: eğer mal istiyorsa onu en zengin edecekler, şeref istiyorsa kendilerine lider yapacaklar, hükümdarlık istiyorsa kral yapacaklar; bir hastalık söz konusuysa tedavisi için mallarını harcayacaklardı. Peygamberimiz (s.a.v.) onu sonuna kadar dinledi, sonra Fussılet sûresinin baş kısmını okudu. Rivayete göre Utbe sûreyi dinlerken yere dayanıp sessiz kaldı; sonra dönüp Kureyş'e bu sözün şiire ya da büyüye benzemediğini söyledi. Ama Kureyş onun görüşünü kabul etmedi.",
              "Kureyş heyetleri, Ebû Tâlib'e de başvurdu. Yeğenine susması için baskı yapmasını istediler. Rivayete göre Ebû Tâlib durumu Peygamberimiz'e açtı; Peygamberimiz ise, mealen, \"Amcacığım, güneşi sağ elime, ayı sol elime koysalar da bu işi bırakmam; ya Allah bu dini üstün kılacak ya da ben bu yolda yok olacağım\" diye cevap verdi. Bu söz, Ebû Tâlib'i etkiledi ve yeğenini bırakmayacağını bildirdi.",
              "Bu dönemde inen sûreler, Mekke'deki mücadelenin kalbini yansıtır. Kâfirûn sûresi, inançta uzlaşmanın olmadığını, herkesin kendi yolundan sorumlu olduğunu bildirir. İhlâs sûresi, Kureyş'in \"Rabbini bize anlat\" sorusu üzerine indiği rivayet edilir (Tirmizî); Allah'ın bir, her şeyin ona muhtaç, doğurmayan ve doğmayan, hiçbir şeyin dengi olmayan bir varlık olduğunu bildirir.",
              "Mekke'de inen âyetler genellikle kısa, etkileyici ve çarpıcıdır; konuları Allah'ın birliği, ahiret, hesap günü, güzel ahlak ve geçmiş peygamberlerin kıssalarıdır. Kureyş, Yahudi din adamlarına danışarak Peygamberimiz'i sınamak için ona Ashâb-ı Kehf, Zülkarneyn ve ruh hakkında sorular yöneltmişti; bu sorular üzerine Kehf sûresinin ilgili kısımlarının indiği rivayet edilir. Ruh hakkında ise İsrâ sûresinde, mealen, bunun Rabbin işlerinden olduğu ve insana ilimden pek az verildiği bildirildi.",
              "Kureyş'in teklifleri, imanın pazarlık konusu olmadığını gösterdi. Peygamberimiz (s.a.v.) ne dünya nimetlerine ne de makama tamah etti; onun için gerçek, hiçbir bedelle değiştirilemezdi. Vahyin bu süreçteki yönlendirici gücü, Müslümanlara da aynı dengeyi verdi: ne uzlaşma adına hakikatten ödün vermek, ne de karşıdakine haksızlık etmek.",
          ],
          "ders": "Hak, pazarlıkla küçültülemez; makam ve mal teklifleri imanın karşısında hiçbir şey ifade etmez."},
         {"baslik": "Boykot Yılları (Şi'b-i Ebî Tâlib)", "tarih": "Nübüvetin 7-10. yılları (yaklaşık 616-619)",
          "metin": [
              "Kureyş'in baskıları ve teklifleri sonuç vermeyince Mekke'nin ileri gelenleri çok daha ağır bir yol seçti: Hâşimoğulları ve Muttalipoğulları ile her türlü alışveriş, evlilik ve görüşmeyi yasaklamak. Bunun için bir ahidname yazıldı ve rivayete göre Kâbe'nin içine asıldı. Boykot, nübüvetin yedinci yılının başında, yaklaşık 616-617 yıllarında başladı.",
              "Hâşimoğulları ve Muttalipoğulları, Müslüman olsun ya da olmasın, Peygamberimiz'i yalnız bırakmamak için kabile bağı gereği onun yanında yer aldı. Yalnızca Ebû Leheb, Kureyş'in tarafına geçti. Bu topluluk, Mekke'nin kenarında Ebû Tâlib'e ait Şi'b denilen vadide toplanarak yaklaşık üç yıl zor şartlarda yaşadı.",
              "Bu yıllar çok ağır geçti. Yiyecek ve içecek sıkıntısı yaşandığı, çocukların açlıktan ağladığının duyulduğu, zaman zaman ağaç yaprakları ve deri parçalarıyla karın doyurulduğu rivayet edilir. Boykottan yalnızca haram aylarda, insanların güvenle dolaşabildiği zamanlarda bir miktar rahatlama olurdu; Peygamberimiz bu aylarda hac için gelenlere davetini ulaştırmaya devam ediyordu. Hakîm b. Hizâm gibi bazı kimseler akrabalık bağı sebebiyle gizlice yiyecek göndermeye çalıştı.",
              "Ebû Tâlib, yeğeninin güvenliği için geceleri onun yatağını değiştirir, oğullarından birini onun yerine yatırırdı; böylece olası bir suikast ihtimaline karşı tedbir alırdı. Bu davranış, onun yeğenine bağlılığının ne kadar güçlü olduğunu gösterir.",
              "Boykot, Kureyş içinde de vicdanı rahatsız etmeye başladı. Hişâm b. Amr, Züheyr b. Ebî Ümeyye, Mut'im b. Adî gibi isimler bu zulme son verilmesi için harekete geçti. Rivayete göre Peygamberimiz, amcasına ahidnamenin güveler tarafından yenip yalnızca Allah'ın adının kaldığını haber vermişti. Ebû Tâlib durumu Kureyş'e bildirdi; sahife açıldığında bu rivayete göre Allah'ın adı dışındaki yazılar silinmişti. Rivayetin ayrıntılarında farklılık olsa da, kaynaklar boykotun yaklaşık üç yıl sonra, nübüvetin onuncu yılında sona erdiğinde birleşir.",
              "Boykot sona erdi; ama bedelini ağır ödemişlerdi. Sağlık bozulmuş, mallar tükenmişti. Buna rağmen cemaat dağılmadı; aksine, ortak çile onları daha da kenetledi. Bu, hem imanın sınandığı hem de akrabalık ve vefa bağının kuvvetini gösteren bir dönemdi.",
          ],
          "ders": "Dayanışma ve vefa, en uzun ve en yorucu sınavlarda bile bir topluluğu ayakta tutar."},
         {"baslik": "Hüzün Yılı: Ebû Tâlib ve Hz. Hatice'nin Vefatı", "tarih": "Nübüvetin 10. yılı (yaklaşık 619)",
          "metin": [
              "Boykotun hemen ardından Peygamberimiz (s.a.v.) iki büyük kayıpla karşılaştı: amcası Ebû Tâlib ile eşi Hz. Hatice'nin vefatı. Bu iki kayıp kısa bir süre içinde yaşandığı için, bu yıl siyer kitaplarında \"Senetü'l-Hüzn\", yani Hüzün Yılı diye anılır.",
              "Ebû Tâlib, Peygamberimiz'i çocukluğundan beri himayesinde büyütmüş, nübüvetten sonra da Kureyş'in baskısına karşı onu savunmuştu. Hasta yatağındayken, Buhârî ve Müslim'deki rivayete göre Peygamberimiz yanına gitti ve, \"Amcacığım, 'lâ ilâhe illallah' de, bu kelime sayesinde Allah katında senin için şahitlik edeyim\" dedi. Yanında Ebû Cehil ve Abdullah b. Ebî Ümeyye de vardı; onlar, \"Abdülmuttalib'in dininden mi ayrılacaksın?\" diyerek onu vazgeçirmeye çalıştı. Ebû Tâlib, Abdülmuttalib'in dininde olduğunu söyleyerek öldü. Peygamberimiz çok üzüldü ve, \"Yasaklanıncaya kadar senin için bağışlanma dileyeceğim\" dedi. Bunun üzerine Tevbe sûresinin, müşrikler için mağfiret dilemeyi yasaklayan âyeti indi.",
              "Hz. Hatice'nin vefatı ise Peygamberimiz için ayrı bir derin acıydı. Kaynaklarda vefat tarihi Ebû Tâlib'den kısa bir süre önce ya da sonra olarak farklı aktarılır; hangisinin önce olduğu kesin değildir. Hz. Hatice, ilk vahiy anında ona güç vermiş, malını ve servetini davete adamış, her sıkıntıda yanında durmuştu. Yaklaşık altmış beş yaşında vefat ettiği rivayet edilir.",
              "Peygamberimiz, onu hayatı boyunca vefayla andı. Hz. Âişe, hiçbir kadına Hz. Hatice'ye duyduğu kadar kıskançlık duymadığını söylemiş; çünkü Peygamberimiz onu çok sık hatırlıyordu. Buhârî ve Müslim'in rivayetine göre bir gün Cebrail gelerek, Hz. Hatice'ye Rabbinden ve kendisinden selâm bildirilmesini, ona cennette gürültü ve yorgunluk olmayan, içi boşluklu inciden bir ev müjdelenmesini söylemişti.",
              "Bu iki desteğin kaybı, Mekke'de Peygamberimiz'in korumasız kalması demekti. Rivayetlere göre Kureyş'in ona karşı tutumu sertleşti ve kendisi, \"Ebû Tâlib'in ölümünden sonra Kureyş bana hoşlanmayacağım şeyler yapmaya cüret etti\" buyurmuştur. Bu dönemde Peygamberimiz, Hz. Sevde ile evlendi; kaynaklar, onun evinin ve çocuklarının bakımı için de bir destek olduğunu belirtir.",
              "Hüzün Yılı, sabrın ve tevekkülün en yoğun yaşandığı dönemlerden biridir. Peygamberimiz acısını Allah'a sığınarak yaşadı; insani üzüntüyü gizlemedi ama isyana da yönelmedi. Bu yıl, ona yeni bir yol aratacak ve Tâif'e doğru ilerleyecekti.",
          ],
          "ders": "Büyük kayıplar karşısında sabır ve Allah'a güven, insanı hem teselli eder hem yeni bir yola hazırlar."},
         {"baslik": "Tâif Yolculuğu", "tarih": "Nübüvetin 10. yılı, Şevval (yaklaşık 619)",
          "metin": [
              "Mekke'de korumasız kalan Peygamberimiz (s.a.v.), daveti başka bir şehre taşımak için Tâif'e gitmeye karar verdi. Tâif, Mekke'nin yaklaşık yüz kilometre kadar güneydoğusunda, serin iklimli, bağları ve bahçeleriyle ünlü bir şehirdi ve Sakîf kabilesi burada yaşıyordu. Yanında yalnızca azatlısı ve evlatlığı Hz. Zeyd b. Hârise vardı; yolculuk büyük ölçüde yürüyerek yapıldı.",
              "Tâif'e varınca Sakîf'in ileri gelenleriyle görüştü. Rivayete göre aralarında üç kardeş vardı. Onlara Allah'ın birliğini anlattı ve kendisine yardım etmelerini istedi. Fakat cevapları sert ve küçümseyiciydi; biri alay etti, diğeri uygunsuz bir söz söyledi. Peygamberimiz onlara, haberin Mekke'ye ulaşmaması için gizli tutmalarını rica etti; bunu da kabul etmediler.",
              "Daha kötüsü, şehrin serserilerini ve çocuklarını onun üzerine saldılar. Taş atıldı, ayakları kanlı hâle geldi, Hz. Zeyd onu korumaya çalışırken başından yaralandı. Sonunda Utbe ve Şeybe'nin bağına sığınabildi. Bir ağacın gölgesinde dinlenirken, ellerini açarak Rabbine yöneldi. Siyer kaynaklarında yer alan, ancak senet bakımından tartışmalı olan meşhur duasında şu mealde sözler geçer: \"Allah'ım, gücümün azlığını, çaresizliğimi ve insanlar nezdinde değersiz görülüşümü sana arz ederim. Sen merhametlilerin en merhametlisisin. Bana yalnızca senin rızan yeter.\"",
              "Utbe ve Şeybe, Mekkeli müşrik olmalarına rağmen acıyıp kölesi Addâs'ı bir tabak üzümle gönderdi. Peygamberimiz üzümü \"Bismillah\" diyerek aldı. Ninovalı Hristiyan olan Addâs buna şaşırdı; Peygamberimiz ona, Hz. Yunus'u hatırlatarak \"o benim kardeşim, o da bir peygamberdi, ben de peygamberim\" dedi. Addâs, rivayete göre eğilip elini ve ayağını öptü.",
              "Dönüş yolunda Karnü's-Se'âlib denilen yerde, Buhârî ve Müslim'in rivayet ettiğine göre Cebrail ve dağlarla görevli melek göründü. Melek, isterse Tâif'in iki yanındaki dağları şehrin üzerine kapatabileceğini söyledi. Peygamberimiz ise, \"Hayır; ben, Allah'ın onların soyundan, kendisine hiçbir şey ortak koşmadan yalnızca Allah'a kulluk edecek kimseler çıkarmasını umuyorum\" diye cevap verdi.",
              "Mekke'ye dönerken Nahle'de kaldığı sırada cinlerden bir grubun Kur'an'ı dinleyip iman ettiği bildirilir; Ahkâf ve Cin sûrelerinde bu olaya işaret vardır. Mekke'ye ancak Mut'im b. Adî'nin himayesiyle girebildi. Tâif yolculuğu, davetin en acı ama aynı zamanda ahlaken en yüksek örneklerinden birini ortaya koydu.",
          ],
          "ders": "Kötülüğe misilleme yerine merhametle karşılık vermek, gerçek gücün ve peygamber ahlakının işaretidir."},
         {"baslik": "İsrâ ve Mi'râc", "tarih": "Nübüvetin 10-12. yılları arası; Recep 27 olarak yaygın bilinir",
          "metin": [
              "Tâif'in ağır sıkıntısının ardından Peygamberimiz (s.a.v.), Allah'tan özel bir ikram gördü: tek bir gecede Mekke'den Kudüs'e, oradan da yüce âlemlere yapılan yolculuk. İsrâ, Mescid-i Haram'dan Mescid-i Aksâ'ya gece yolculuğunu; Mi'râc ise oradan göğe yükselişi ifade eder. Olayın tarihi hakkında kaynaklarda farklı görüşler vardır; halk arasında Recep ayının yirmi yedinci gecesi olarak bilinir.",
              "İsrâ sûresi, mealen, \"Kulunu bir gece Mescid-i Haram'dan, çevresini mübarek kıldığımız Mescid-i Aksâ'ya götüren Allah'ın şanı yücedir\" diye başlar. Necm sûresinde de Peygamberimiz'in Sidretü'l-Müntehâ yanında gördükleri anlatılır. Ayrıntılar ise Buhârî ve Müslim gibi sahih hadis kaynaklarında geçer.",
              "Rivayete göre Peygamberimiz Kâbe yakınında, Hatîm denilen yerde uyku ile uyanıklık arasında iken Cebrail geldi, göğsünü açıp kalbini zemzemle yıkadı ve iman ile hikmetle doldurdu. Ardından Burak denilen bineğe bindirildi ve Mescid-i Aksâ'ya götürüldü. Orada bütün peygamberlere imam olup namaz kıldırdı.",
              "Daha sonra Cebrail eşliğinde semalara yükseldi. Hadislerde, birinci gökte Hz. Âdem'i, ikincide Hz. Yahya ve Hz. İsa'yı, üçüncüde Hz. Yusuf'u, dördüncüde Hz. İdris'i, beşincide Hz. Harun'u, altıncıda Hz. Musa'yı, yedincide ise Beyt-i Ma'mûr'a yaslanmış Hz. İbrahim'i gördüğü anlatılır. Sonra Sidretü'l-Müntehâ'ya ulaştı; orada Allah'ın bildirdiği şekilde vahiy aldı.",
              "Bu yolculuğun en önemli armağanı namaz oldu. İlk olarak günde elli vakit namaz farz kılındı. Dönüşte Hz. Musa'nın tavsiyesiyle Peygamberimiz defalarca Rabbine müracaat etti ve sayı beşe indirildi; ancak sevap elli vakit olarak kaldı. Ayrıca Bakara sûresinin son iki âyetinin de bu vesileyle verildiği rivayet edilir. Bu yüzden namaz, mü'minin Mi'râcı olarak anılır.",
              "Sabah olunca Peygamberimiz olayı anlattığında, müşrikler alay etti; bazı yeni Müslümanların imanında bile sarsıntı oldu. Rivayete göre Hz. Ebû Bekir, \"O söylediyse doğrudur\" diyerek tasdik etti ve bu yüzden \"es-Sıddîk\" lakabıyla anıldı. Peygamberimiz, Mescid-i Aksâ'yı kendilerine tarif ettiğinde de tarifin doğruluğu anlaşıldı. Olay, vahye teslimiyetin ve imanda sebatın önemli bir örneği olarak kaldı.",
          ],
          "ders": "Namaz, insanın Rabbine yükseldiği, zorluklar içinde teselli bulduğu bir buluşmadır."},
         {"baslik": "Akabe Biatları ve Medine'de İslâm", "tarih": "Nübüvetin 11-13. yılları (yaklaşık 620-622)",
          "metin": [
              "Mekke'de davet çok zorlaşınca Peygamberimiz (s.a.v.) her yıl hac mevsiminde şehre gelen kabilelere kendini tanıtıp Allah'ın dinini anlatmaya devam etti. Çoğu kabile ya soğuk davrandı ya da ret cevabı verdi. Ancak Allah, bu çabanın karşılığını beklenmedik bir yerden hazırladı: Yesrib, yani sonradan Medine adını alacak şehir.",
              "Yesrib'de Evs ve Hazrec kabileleri uzun yıllardır birbiriyle savaşıyordu; yakın zamanda yaşanan Buâs savaşı da onları yıpratmıştı. Şehirde yaşayan Yahudilerden, yakında bir peygamberin geleceğini sık sık duymuşlardı. Nübüvetin on birinci yılında, hac mevsiminde Akabe denilen yerde Hazrec kabilesinden altı kişi Peygamberimiz'le görüştü, daveti dinledi ve Müslüman oldu. Dönüşte şehirlerinde İslâm'ı anlatmaya başladılar.",
              "Ertesi yıl, nübüvetin on ikinci yılında, aralarında Evs'ten kişilerin de bulunduğu on iki kişi Akabe'de Peygamberimiz'le buluştu ve ona biat etti. Buna Birinci Akabe Biatı denir. Biat metninde Allah'a şirk koşmamak, hırsızlık ve zina yapmamak, çocukları öldürmemek, iftira etmemek ve iyilikte Peygamberimiz'e karşı gelmemek vardı. Peygamberimiz, onlara Kur'an öğretmesi için Hz. Mus'ab b. Umeyr'i gönderdi.",
              "Hz. Mus'ab, Es'ad b. Zürâre'nin evinde kalıp Medine'de güzel ahlakı ve Kur'an'ı anlattı. Yumuşak üslubu sayesinde Üseyd b. Hudayr ve Sa'd b. Muâz gibi kabile liderleri Müslüman oldu. Sa'd b. Muâz'ın Müslüman olmasından sonra kabilesinin neredeyse tamamının İslâm'a girdiği rivayet edilir. Bir yıl içinde Medine'de hemen her evde Peygamberimiz'in adı anılır oldu.",
              "Nübüvetin on üçüncü yılında hac mevsiminde, yetmiş üç erkek ve iki kadından oluşan bir grup Medineli Müslüman Mekke'ye geldi. Gece vakti, Akabe'de gizlice Peygamberimiz'le buluştular. Amcası Hz. Abbas, henüz Müslüman olmamasına rağmen yeğeninin güvenliği için toplantıda hazır bulundu ve Medinelilerden net bir söz istedi. Medineliler, Peygamberimiz'e kendileri ve ailelerini koruduğu gibi onu da koruyacaklarına söz verdiler. Buna İkinci Akabe Biatı veya Büyük Akabe Biatı denir.",
              "Bu görüşmede on iki temsilci (nakîb) seçildi. Her biri kendi kabilesinden sorumlu olacaktı. Bu biat, Medine'de İslâm'ın kök salmasının ve Peygamberimiz'in oraya hicretinin temelini attı. Mekke'de yıllarca sabırla ekilen tohum, artık yeni bir toprakta filizleniyordu.",
          ],
          "ders": "Sabırla sürdürülen samimi çağrı, beklenmedik bir kapıyı açabilir; iyi niyetli bir gönül, tüm toplumu değiştirebilir."},
         {"baslik": "Hicret Hazırlığı ve Hicret Gecesi", "tarih": "Nübüvetin 13. yılı (yaklaşık 622)",
          "metin": [
              "İkinci Akabe Biatı'ndan sonra Peygamberimiz (s.a.v.) Müslümanlara Medine'ye hicret etmelerine izin verdi. Mekke'deki Müslümanlar, gruplar hâlinde ve çoğu gizlice yola çıktı. İlk hicret edenlerden biri Hz. Ebû Seleme'ydi; Hz. Ömer de yola çıkarken Kâbe'yi tavaf edip açıkça meydan okuduğu rivayet edilir. Mallarını ve evlerini bırakıp yola düştüler; çünkü iman yurttan, mülkten daha değerliydi.",
              "Peygamberimiz ise Allah'tan izin gelinceye kadar beklemişti. Hz. Ebû Bekir hicret etmek isteyince, ona \"Acele etme, belki Allah sana bir arkadaş verir\" buyurdu; Hz. Ebû Bekir de bu sözden Peygamberimiz'le birlikte gideceğini anladı ve iki deve hazırlayıp bekledi.",
              "Kureyş, durumu fark edince, Dârünnedve'de toplanıp Peygamberimiz hakkında karar almak istedi. İbn İshak'a göre, her kabileden birer genç seçilip birlikte saldırması önerildi ki sorumluluk bütün kabilelere dağılsın. Enfâl sûresi, mealen, \"Hani o kâfirler seni tutuklamak, öldürmek ya da sürgün etmek için tuzak kuruyorlardı; onlar tuzak kurarken Allah da tuzak kuruyordu\" buyurur. Allah, Cebrail aracılığıyla Peygamberimiz'i durumdan haberdar etti.",
              "Peygamberimiz, o gece yatağına Hz. Ali'yi yatırdı ve ona, kendisine bırakılan emanetleri sahiplerine iade etmesini söyledi; Mekkeliler bile, düşmanlıklarına rağmen kıymetli eşyalarını ona emanet ederlerdi. Evin etrafını saran gençlerin arasından, Allah'ın izniyle fark edilmeden çıktı. Rivayete göre Yâsin sûresinin ilk âyetlerini okuyarak onların arasından geçti. Doğruca Hz. Ebû Bekir'in evine gitti ve birlikte şehrin güneyindeki Sevr Dağı'ndaki mağaraya yöneldiler.",
              "Mağarada üç gece kaldılar. Hz. Ebû Bekir'in oğlu Abdullah geceleri haber getiriyor, kölesi Âmir b. Füheyre koyunlarını sürerek izleri siliyordu. Kızı Hz. Esmâ ise yiyecek taşıyordu; yiyecek bağını kuşağını ikiye bölerek bağladığı için \"Zâtü'n-Nitâkayn\" (iki kuşak sahibi) diye anılır. Müşrikler mağaranın ağzına kadar geldi. Buhârî ve Müslim'deki rivayete göre Hz. Ebû Bekir, \"Ey Allah'ın Resûlü, biri eğilip baksa bizi görür\" dedi. Peygamberimiz, \"Ey Ebû Bekir, üçüncüleri Allah olan iki kişi hakkında ne düşünürsün?\" cevabını verdi. Tevbe sûresi de bu anı, mealen, \"Hani ikisi mağaradaydı; arkadaşına 'Üzülme, Allah bizimle beraberdir' diyordu\" diye anar.",
              "Üç gün sonra Abdullah b. Ureykıt'in rehberliğinde, kıyı yolundan Medine'ye doğru yola çıktılar. Hicret, hicrî takvimin başlangıcı oldu. Tarih olarak Rebîülevvel ayına, milâdî 622 yılının Eylül ayına denk gelir. Mekke dönemi, yaklaşık on üç yıllık sabır, sınav ve davetin ardından sona erdi; Medine dönemi ise, İslâm'ın toplumsal hayata yerleştiği yeni bir sayfa olarak başlıyordu.",
          ],
          "ders": "Tevekkül, gerekli tedbiri almakla birlikte sonucu Allah'a bırakmaktır; Allah'ın yardımı, sabredenlerle birlikte olur."},
     ]},
    {"id": "medine", "ad": "Medine Hayatı", "emoji": "🌴", "alt": "Hicretten vefata (622-632)",
     "tanitim": "Hicretten vefatına kadar geçen Medine dönemi: toplumun kuruluşu, savaşlar ve antlaşmalar, Mekke'nin fethi ve Veda Haccı.",
     "sayfalar": [
         {"baslik": "Sevr'den Medine'ye: Yolculuk ve Kuba", "tarih": "Hicret'in 1. yılı, Rebîülevvel (yaklaşık Eylül 622)",
          "metin": [
              "Peygamberimiz (s.a.v.) ve Hz. Ebû Bekir, Mekke'den ayrıldıktan sonra Sevr Mağarası'nda üç gece kaldılar. Kureyş, onları bulana büyük bir ödül vaat etmiş, her yöne arayıcılar göndermişti. Takipçiler mağaranın ağzına kadar geldiğinde Hz. Ebû Bekir endişelendi. Peygamberimiz (s.a.v.) onu teselli etti. Kur'an bu anı mealen şöyle anar: \"Üzülme, Allah bizimle beraberdir.\" (Tevbe, 40)",
              "Bu üç gün boyunca mağaradaki iki yolcunun işlerini sessizce yürüten güvenilir kişiler vardı. Hz. Ebû Bekir'in oğlu Abdullah geceleri Mekke'deki haberleri getiriyor, kızı Hz. Esmâ yiyecek ulaştırıyordu. Rivayete göre Hz. Esmâ, azık torbasını bağlamak için kuşağını ikiye böldüğü için \"iki kuşak sahibi\" anlamında \"Zâtünnitâkayn\" diye anıldı. Çoban Âmir b. Füheyre ise koyunlarını sürerek ayak izlerini örtüyordu.",
              "Üçüncü gecenin ardından yola çıkıldı. Yol göstermek üzere, henüz Müslüman olmamakla birlikte güvenilir ve yolları iyi bilen Abdullah b. Ureykıt tutulmuştu. Sahil yolundan, bilinen kervan güzergâhlarından uzak bir hat izlendi. Yolculuk sırasında Sürâka b. Mâlik'in ödül hırsıyla yolcuları takip ettiği, atının birkaç kez yere saplanması üzerine vazgeçip eman dilediği Buhârî'de anlatılır.",
              "Kafile günler süren bir yolculuktan sonra Medine'ye yaklaştı. Medineliler haberi almışlar, her sabah şehrin dışına çıkıp sıcak basana kadar yolu gözlüyorlardı. Peygamberimiz (s.a.v.), Rebîülevvel ayında bir Pazartesi günü Medine'nin güneyindeki Kuba köyüne ulaştı. Halk sevinçle onu karşıladı, Medine'nin evlerinden ve yollarından hamd ve tekbir sesleri yükseldi.",
              "Kuba'da Amr b. Avf oğullarının yanında, rivayete göre Külsüm b. Hidm'in evinde misafir oldu. Burada ilk iş olarak bir mescid inşa edildi; Peygamberimiz (s.a.v.) de taş taşıdı. Bu mescid, Kur'an'da \"ilk günden takvâ üzerine kurulan mescid\" olarak övülen yer kabul edilir (Tevbe, 108). Hz. Ali de Mekke'deki emanetleri sahiplerine teslim ettikten sonra yürüyerek gelip kafileye katıldı.",
              "Bu yolculuk, Mekke'de on üç yıl süren sabrın ardından yeni bir sayfanın açıldığını gösterir. Kaynaklar, Medine'nin çocuklarının ve kadınlarının evlerinin damlarına çıkıp karşılama sevincini yaşadığını anlatır. Hz. Enes'in rivayetine göre Peygamberimiz (s.a.v.)'in geldiği gün Medine'de her şey aydınlanmış gibiydi. Müslümanlar, uzun süren zulmün ardından ilk defa kendi yurtlarında güven içinde ibadet edebileceklerini hissettiler.",
              "Peygamberimiz (s.a.v.) Kuba'da birkaç gün kaldıktan sonra Medine merkezine doğru yola çıktı. Yolda Salim b. Avf oğullarının yurdunda ilk Cuma namazını kıldırdığı rivayet edilir. Böylece on üç yıl süren sıkıntıdan sonra Müslümanlar için yeni bir dönem başlamış oldu.",
          ],
          "ders": "Gerçek tevekkül, her tedbiri aldıktan sonra sonucu Allah'a bırakmaktır."},
         {"baslik": "Mescid-i Nebevî ve Suffe", "tarih": "Hicret'in 1. yılı",
          "metin": [
              "Kuba'dan ayrılan Peygamberimiz (s.a.v.) devesi üzerinde Medine'ye girdi. Yol boyunca her kabile, onu kendi evine misafir etmek için devenin yularına yapışıyor, ısrarla davet ediyordu. O ise her seferinde aynı cevabı verdi: Deve Allah tarafından emrolunmuştur, bırakın yürüsün. Deve, sonunda Neccâroğulları yurdunda, iki yetim çocuğa ait bir hurma kurutma yerinde çöktü.",
              "Peygamberimiz (s.a.v.) o gece dayısının oğulları Neccâroğulları'na yakın olan Hz. Ebû Eyyûb el-Ensârî'nin evinde misafir oldu. Arsanın sahibi çocukları çağırdılar; çocuklar bedelsiz vermek istedilerse de Peygamberimiz (s.a.v.) arsayı satın aldı. Bu yer hurmalık ve bir miktar harabe, kimi mezarlardan oluşuyordu. Hurma ağaçları kesildi, yer düzeltildi.",
              "Mescidin yapımına bizzat Peygamberimiz (s.a.v.) de katıldı. Muhacirler ve Ensâr, omuzlarında kerpiç ve taş taşıyor, kimi zaman birlikte beyitler okuyarak çalışıyordu. Temel taşlardan, duvarlar kerpiçten, direkler hurma kütüklerinden, çatı hurma dallarından yapıldı. Süslü, gösterişli bir yapı değildi; hedef, ibadetin ve toplanmanın yapılacağı sade bir mekân kurmaktı.",
              "Mescid yalnızca namaz kılınan bir yer olmadı. İlim burada öğretildi, elçiler burada ağırlandı, toplum işleri burada görüşüldü. Hz. Peygamber'in hanımları için mescide bitişik küçük odalar yapıldı. Böylece Peygamberimiz (s.a.v.) evi ve mescidi birbirine yakın bir hayat kurdu.",
              "Mescidin bir kenarında gölgelik gibi bir bölüm ayrıldı; buraya \"Suffe\" denir. Evi, ailesi olmayan fakir Muhacirler burada kalırdı. Bunlara Ashâb-ı Suffe denir; sayıları dönem dönem değişti. Gündüz çalışıp kazananlar olduğu gibi çoğu zamanını ilim öğrenmeye ayırırdı. Hz. Ebû Hüreyre de bu topluluğun içinde bulunmuştu. Peygamberimiz (s.a.v.) onların hâlini sorar, sadaka ve hediyelerden onlara pay ayırırdı.",
              "Mescidin yapımı sırasında kıble Kudüs yönündeydi ve cemaat o tarafa dönerek namaz kılıyordu. Mescidin bir köşesinde ilk dönemlerde yaralıların tedavi edildiği, misafirlerin ağırlandığı da anlatılır. Peygamberimiz (s.a.v.), hurma kütüğüne dayanarak hutbe okurdu; rivayete göre sonradan minber yapılınca kütük inlemiş, sahabe bunu Peygamberimiz (s.a.v.)'e duyulan sevginin bir işareti olarak aktarmıştır. Bu sade yapı, İslam medeniyetinin ilk çekirdeği oldu.",
              "Mescid-i Nebevî bugün de dünyanın dört bir yanından gelen ziyaretçilerin uğrak yeridir. Fakat onun asıl değeri, taşından çok o gün kurulan anlayıştadır: ibadet, ilim ve dayanışma bir arada olmalıdır.",
          ],
          "ders": "Mescid, yalnızca ibadet edilen değil, ilim ve dayanışmanın da kurulduğu toplum merkezidir."},
         {"baslik": "Muhacir ve Ensâr Kardeşliği", "tarih": "Hicret'in 1. yılı",
          "metin": [
              "Medine'ye gelen Muhacirler, Mekke'de mallarını, evlerini ve işlerini geride bırakmışlardı. Medine'de ise geçim büyük ölçüde tarım ve hurmalığa dayanıyordu. Bu insanların barınma ve geçim ihtiyacını karşılamak gerekiyordu. Peygamberimiz (s.a.v.) bu sorunu, sevgi ve sorumluluğa dayalı bir kardeşlik bağıyla çözdü.",
              "Rivayetlere göre Peygamberimiz (s.a.v.), Muhacirleri Ensâr'dan birer kişiyle kardeş yaptı. Kardeşlik, yalnızca söz değildi; bir süre mirasta bile birbirine vâris sayıldılar. Daha sonra Kur'an'daki miras hükümleri inince bu uygulama sona erdi, fakat dostluk ve yardımlaşma devam etti. Bu kardeşlik eşleştirmelerinde bazı isimler rivayetle bilinir: Ebû Bekir ile Hârice b. Zeyd, Ömer ile İtbân b. Mâlik gibi.",
              "Bu kardeşliğin en çok anlatılan örneklerinden biri Abdurrahman b. Avf ile Sa'd b. Rebî arasındadır. Sa'd, malını ve evini ikiye bölüp yarısını kardeşine vermek istedi. Abdurrahman b. Avf ise teşekkür etti ve sadece çarşının yolunu sordu. Ticaret bilgisiyle çalışmaya başladı, kısa sürede kendi geçimini sağladı. Buhârî'de geçen bu olay, hem verenin cömertliğini hem de alanın izzetini gösterir.",
              "Ensâr'ın bu tutumu Kur'an'da da övülür. Mealen: Onlar, kendi ihtiyaçları olsa bile kardeşlerini kendilerine tercih ederler. (Haşr, 9) Bir başka rivayete göre Ensâr, hurmalıklarını Muhacirlerle paylaşmak istediklerini Peygamberimiz (s.a.v.)'e bildirmişti. Peygamberimiz (s.a.v.) ise çalışarak karşılıksız yük olmamaları ve emeğin ortak yapılması şeklinde bir düzen önerdi.",
              "Muhacirler zamanla işlerini kurdu, yeni evlerine yerleşti; bazıları ticarete, bazıları tarıma yöneldi. Böylece Mekke'den gelenlerin Medine'de güçlü bir toplum içinde yerleşmesi sağlandı. Kardeşlik, Medine toplumunun ilk güçlü harcıydı.",
              "Kardeşlik anlayışı yalnızca maddi yardımla sınırlı kalmadı. Ensâr, Muhacirleri evlerine aldı, onlara yemek yedirdi, hastalandıklarında baktı. Muhacirler de sabır ve şükürle geçindi; bir şekilde yük olmamaya, emeğiyle kazanmaya gayret ettiler. Hz. Peygamber'in \"Kişi sevdiği ile beraberdir\" sözü, bu dostluğun ahiret boyutunu da hatırlatır. Aus ve Hazrec arasındaki eski düşmanlıkların bu kardeşlikle yumuşadığı da kaynaklarda vurgulanır; Kur'an, kalpleri birleştirmenin Allah'ın bir nimeti olduğunu bildirir (Âl-i İmrân, 103).",
              "Bu uygulama bize bir şey öğretir: Bir toplumda iyi niyet yetmez; sevgi, somut paylaşımla gerçek olur. Verenin gururu, alanın utancı olmadığında yardım gerçek anlamını bulur.",
          ],
          "ders": "Gerçek kardeşlik, paylaşmakla ve karşılıklı saygıyla kurulur."},
         {"baslik": "Medine Vesikası", "tarih": "Hicret'in 1. yılı",
          "metin": [
              "Medine tek bir topluluktan oluşmuyordu. Müslüman Muhacirler ve Ensâr'ın yanı sıra çok tanrıcı Arap kabileleri ve birkaç Yahudi kabilesi şehirde yaşıyordu. Aus ve Hazrec kabileleri uzun yıllar süren iç savaşlardan yorgun düşmüştü. Peygamberimiz (s.a.v.) bu karışık yapıda barışın ve düzenin nasıl korunacağını yazılı bir metinle ortaya koydu.",
              "İbn İshak'ın aktardığı bu metne tarihçiler \"Medine Vesikası\" veya \"Medine Sözleşmesi\" der. Metnin ayrıntıları ve ne zaman tek bir belge olarak yazıldığı konusunda araştırmacılar arasında tartışma vardır; ancak ana hatları siyer kaynaklarında kabul görür. Vesikanın temel fikri, Medine'de yaşayanların ortak bir toplum, bir \"ümmet\" oluşturmasıydı.",
              "Sözleşmeye göre Müslümanlar bir topluluk oluşturuyor, kan davaları ve fidye gibi konularda eski kabile düzenine uygun şekilde adaletle sorumluluk üstleniyorlardı. Yahudi kabileleri kendi dinlerinde serbest olacak, Medine'nin savunmasında ve şehre saldırı hâlinde birlikte hareket edeceklerdi. Medine, kutsal ve dokunulmaz bir şehir sayılıyordu.",
              "Vesikada suçu işleyenin kendi sorumluluğunu taşıması, mazlumun korunması, haksızlık yapana ve suçluya yardım edilmemesi gibi ilkeler vardı. Anlaşmazlık çıkarsa son hakem Allah ve Peygamberi olacaktı. Böylece şehirde bir hukuk ve düzen çerçevesi oluştu.",
              "Bu belge, inançları farklı olan insanların aynı şehirde güven içinde yaşayabilmesi için atılmış önemli bir adım olarak görülür. Söz verildi ve Peygamberimiz (s.a.v.) bu sözlere bağlı kaldı. Ancak sonraki yıllarda bazı kabilelerin antlaşmayı bozduğu rivayet edilir; bunu ilerleyen sayfalarda göreceğiz.",
              "Bu belge, devlet yönetimi ve hukuk açısından da dikkat çekicidir. Savaş ve barış kararlarının topluca alınması, suçta bireysel sorumluluk, mazlumu koruma ve dışarıdan gelecek saldırıya karşı ortak savunma gibi maddeler, o dönem Arap kabile geleneğinde alışılmış olandan farklıydı. Bu yüzden birçok araştırmacı, vesikayı Medine'de yeni bir siyasi ve hukuki düzenin başlangıcı sayar.",
              "Medine Vesikası bize toplumsal barışın yolunu gösterir: Farklılıklar yok sayılarak değil, ortak kurallar, karşılıklı haklar ve verilen sözlere sadakatle birlikte yaşanabilir hâle gelir.",
          ],
          "ders": "Farklı inançlardan insanlar, adalet ve verilen sözün korunmasıyla aynı şehirde barış içinde yaşayabilir."},
         {"baslik": "Ezanın Başlaması ve Kıblenin Kâbe'ye Çevrilmesi", "tarih": "Hicret'in 1-2. yılı",
          "metin": [
              "Medine'de Müslümanların sayısı arttıkça namaz vakitlerini duyurmanın bir yolu aranmaya başlandı. Önce vakti gelince insanların kendiliğinden toplanması düşünüldü. Kimileri borazan, kimileri çan önerdi; fakat bunlar başka toplulukların âdetlerini hatırlattığı için Müslümanların ortak sesi olacak daha uygun bir çözüm aranıyordu.",
              "Hadislere göre bu sırada Abdullah b. Zeyd rüyasında ezan sözlerini duydu ve sabahleyin Peygamberimiz (s.a.v.)'e anlattı. Peygamberimiz (s.a.v.) bu rüyanın doğru bir rüya olduğunu söyledi. Hz. Ömer de aynı rüyayı gördüğünü bildirdi. Peygamberimiz (s.a.v.), sesi güzel ve gür olduğu için bu sözleri Hz. Bilâl'e öğretmesini istedi. Böylece Hz. Bilâl, İslam'ın ilk müezzini oldu.",
              "Ezanın sözleri, Allah'ın büyüklüğünü, tevhidi, Peygamberin elçiliğini ve namaza, kurtuluşa çağrıyı dile getirir. Medine'nin damlarında yükselen bu ses, Mekke'de gizlice ibadet edilen yıllardan sonra açık bir ibadet düzeninin habercisiydi. Bir zamanlar Mekke'de işkence gören Hz. Bilâl'in sesi, şimdi şehrin ufkunda duyuluyordu.",
              "Hicretten sonra Müslümanlar yaklaşık on altı veya on yedi ay boyunca Kudüs'teki Beyt-i Makdis'e doğru namaz kıldılar. Peygamberimiz (s.a.v.), Kâbe'ye yönelmeyi gönülden arzu ediyordu; çünkü Kâbe, Hz. İbrahim'in kıblesiydi. Bu arzusu üzerine gökyüzüne bakıp beklediği Kur'an'da mealen şöyle anlatılır: Biz senin yüzünü sık sık göğe çevirdiğini görüyoruz; seni hoşnut olacağın kıbleye çevireceğiz. (Bakara, 144)",
              "Rivayete göre bu emir namaz kılınırken geldi ve cemaat, namazın ortasında yönünü Kâbe'ye çevirdi. Bu yüzden Medine'deki mescide \"Mescid-i Kıbleteyn\", yani iki kıbleli mescid denir. Kıblenin değişmesi kimilerini şüpheye düşürdü; Kur'an bunun, Peygambere uyanlarla başka yöne dönenleri ayırmak için de bir sınama olduğunu bildirir.",
              "Ezanın ilk günlerde yalnızca Hz. Bilâl tarafından değil, sonraki dönemlerde Abdullah b. Ümmü Mektûm gibi başka müezzinler tarafından da okunduğu bilinir. Peygamberimiz (s.a.v.), Hz. Bilâl'in ezanını sevdiğini ve ona \"Bilâl, namazla bizi rahatlat\" dediğini hadis kaynakları aktarır. Namaz, onların gözünde bir yük değil, huzur ve dinlenme anıydı.",
              "Bu iki olay, ibadetin hem şekil hem ruh yönünü bize gösterir. Ezan Müslümanlara ortak bir çağrı, Kâbe ortak bir yön verdi. Dünyanın her yerindeki Müslümanlar bugün aynı yöne dönerek bir arada olduklarını hissederler.",
          ],
          "ders": "Ortak çağrı ve ortak yön, farklı insanları tek bir ümmet bilinciyle birleştirir."},
         {"baslik": "Oruç, Zekât ve Medine Toplumunun Kuruluşu", "tarih": "Hicret'in 2. yılı, Şâban-Ramazan",
          "metin": [
              "Medine'de toplum yavaş yavaş şekillenirken ibadet ve ahlak düzenini belirleyen hükümler de indirilmeye devam ediyordu. Hicretin ikinci yılında, Kıble'nin değişmesinin ardından, Ramazan orucu farz kılındı. Kur'an mealen şöyle der: Ey iman edenler! Oruç, sizden öncekilere farz kılındığı gibi size de farz kılındı; umulur ki korunursunuz. (Bakara, 183)",
              "Oruç, yalnızca aç kalmak değil, nefsi terbiye etmek, sabrı öğrenmek ve yoksulun hâlini yaşayarak anlamaktır. İlk Ramazan, Hicret'in ikinci yılında geldi. Müslümanlar o Ramazan'ın başlarında Medine'de iftar ve sahur düzenini öğrendiler. Aynı ayın sonunda Fıtır sadakası, yani fitre verilmesi ve Ramazan Bayramı namazı da başladı.",
              "Zekât da bu dönemde farz oldu. Zekât, Mekke'de de iyilik ve infak emriyle övülmüştü, fakat belli ölçülerle ve düzenli bir sistem hâlinde Medine'de yerleşti. Zenginin malında yoksulun hakkı vardır; bu hak bir lütuf değil, Allah'ın koyduğu bir sorumluluktur. Zekât, toplumda zenginlik ve yoksulluk arasındaki uçurumu azaltan bir dayanışma yoludur.",
              "Medine'de aile hayatına, ticarete ve komşuluk ilişkilerine dair ahlaki ilkeler de netleşti. Faiz, haksız kazanç, yalan ve hile gibi toplumu zayıflatan davranışlar yasaklandı; adalet, emanet ve verilen sözün tutulması vurgulandı. Peygamberimiz (s.a.v.) hem öğreten hem de uygulayan biriydi. Kendisi gibi sahabe de bu değerlerin canlı örneği olmaya çalıştı.",
              "Böylece Medine'de, mescidi, çarşısı, ibadet ve adalet düzeniyle bir toplum kuruldu. Bu toplum Mekke'den gelen ve Medine'de yaşayan insanları ortak bir değerler çerçevesinde birleştirdi. Güçlü olmak yalnızca asker ve silahla değil; ahlak, dayanışma ve düzenle mümkündü.",
              "Ramazan'da Kur'an'ın indirilmeye başlandığı da Bakara suresinde hatırlatılır. Bu yüzden Ramazan, hem oruç hem de Kur'an ayı olarak kutlanır. Sahabe, gündüz oruç tutar, geceleri teravih ve diğer ibadetlerle ayı değerlendirirdi. Peygamberimiz (s.a.v.), Ramazan'da cömertliği daha da artardı; rivayete göre o ay estiği zaman bereketli bir rüzgâr gibi bol bol verirdi.",
              "Her yıl oruç tutan veya zekât veren bir Müslüman, aslında o ilk Medine toplumunun mirasını sürdürmektedir.",
          ],
          "ders": "Oruç ve zekât, hem kişiyi arındırır hem de toplumu dayanışmayla ayakta tutar."},
         {"baslik": "Bedir Savaşı", "tarih": "Hicret'in 2. yılı, 17 Ramazan (yaklaşık Mart 624)",
          "metin": [
              "Kureyş, Müslümanları Mekke'den çıkarmış, mallarına el koymuştu. Müslümanlar ise Şam'dan dönen büyük bir Kureyş ticaret kervanını beklemeye çıktı. Kervanın başında Ebû Süfyân vardı. Kervan yolunu değiştirip kurtulunca, Mekke'den Ebû Cehil'in önderliğinde yaklaşık bin kişilik bir ordu yola çıkmıştı. Müslümanlar ise üç yüz on küsur kişiydi; yanlarında çok az at ve az sayıda deve vardı.",
              "Peygamberimiz (s.a.v.) durumu sahabe ile istişare etti. Muhacirler destek verdi; Ensâr adına Sa'd b. Muâz, \"Denizi aşmamızı emretsen seninle birlikte aşarız\" diyerek tam bağlılık bildirdi. Müslümanlar Bedir kuyularının yakınında konakladılar. Gece yağmur yağdı; Kur'an bunu bir rahmet olarak anar. Peygamberimiz (s.a.v.) Allah'a dua ederek yardım diledi.",
              "Savaş, Ramazan'ın on yedinci günü, tek tek mücadelelerle başladı. Kureyş'ten üç seçkin savaşçı meydan okudu; Hz. Hamza, Hz. Ali ve Ubeyde b. Hâris bunlarla karşılaştı. Ardından genel çarpışma başladı. Müslümanlar disiplinli ve kararlı davrandı; Kur'an, o gün Allah'ın yardımının melekler aracılığıyla da geldiğini bildirir (Âl-i İmrân, 123-125; Enfâl, 9).",
              "Sonunda Kureyş yenildi. Yaklaşık yetmiş kişi öldü, yaklaşık yetmiş kişi esir alındı; bunların arasında Ebû Cehil de vardı. Müslümanlardan ise on dört kişi şehit oldu. Bu sayılar kaynaklara göre küçük farklar gösterebilir ama genel tablo böyledir. Bedir, Kur'an'da \"Furkan günü\", yani hak ile bâtılın ayrıldığı gün olarak anılır.",
              "Esirlere iyi davranıldı. Okuma yazma bilenlerin, Medineli çocuklara yazı öğretmesi karşılığında serbest bırakıldığı rivayet edilir. Esirlerin durumu konusunda Kur'an'da bir uyarı da indi; savaş ganimeti ve fidye konusunda sahabe arasında farklı görüşler vardı. Böylece Müslümanlar, zaferin kibirle değil adaletle taçlanması gerektiğini öğrendi.",
              "Savaşın ardından Bedir kuyularının yakınında şehitler defnedildi. Peygamberimiz (s.a.v.), Medine'ye dönerken yolda esirleri sahabeye emanet etti ve onlara iyi davranmalarını tavsiye etti. Rivayete göre bazı sahabe esirlere kendi ekmeklerini verip kendileri hurma ile yetindi. Zaferin hemen ardından yapılan bu merhamet, İslam'ın savaş ahlakına dair önemli bir örnektir.",
              "Bedir, az sayıda ama inançlı insanların, hazırlık, istişare, tevekkül ve dua ile zorlukları aşabileceğini gösteren bir olay olarak hatırlanır. Zafer, Müslümanların Arap yarımadasında dikkate alınan bir güç olduğunu da gösterdi.",
          ],
          "ders": "Hazırlık, istişare ve tevekkül birleştiğinde azlık çokluğa karşı da güç bulabilir."},
         {"baslik": "Uhud Savaşı", "tarih": "Hicret'in 3. yılı, Şevval (yaklaşık Mart 625)",
          "metin": [
              "Bedir'deki yenilginin acısı Mekke'de unutulmamıştı. Kureyş, intikam ve itibarını geri kazanmak için yaklaşık üç bin kişilik bir ordu hazırladı. Ordu, Medine yakınlarına geldi. Peygamberimiz (s.a.v.) önce şehir içinde savunma yapmayı düşünmüş, fakat genç sahabenin ısrarı üzerine Medine dışında, Uhud Dağı eteğinde karşılaşmaya karar verilmişti.",
              "Müslümanlar yaklaşık bin kişiyle yola çıktı. Yolda münafıkların başı Abdullah b. Übey, yaklaşık üç yüz kişiyle ordudan ayrıldı. Geriye kalan yaklaşık yedi yüz kişi Uhud'da savaş düzeni aldı. Peygamberimiz (s.a.v.) arkadan dolaşma ihtimaline karşı Ayneyn tepesine elli kadar okçu yerleştirdi ve Abdullah b. Cübeyr'i başlarına getirdi. Ne olursa olsun yerlerini terk etmemelerini emretti.",
              "Savaşın başında Müslümanlar üstünlük sağladı. Kureyş saflarının dağıldığını gören bazı okçular, savaşın kazanıldığını düşünerek ganimet toplamak için tepeden indi. Abdullah b. Cübeyr ve az sayıda arkadaşı emre bağlı kalmaya çalıştı. Hâlid b. Velîd bu boşluğu görüp süvarilerle arkadan saldırdı. Müslümanlar iki ateş arasında kaldı.",
              "Bu karışıklıkta Hz. Hamza dahil yetmiş kadar sahabi şehit oldu. Peygamberimiz (s.a.v.) yaralandı; dişi kırıldı, yüzü kanadı. Bir ara Peygamberimiz (s.a.v.)'in öldüğü söylentisi yayıldı; ancak Kâ'b b. Mâlik onun sağ olduğunu fark edip müjdeledi. Mus'ab b. Umeyr, Talha b. Ubeydullah ve başka sahabiler onu korumak için büyük fedakârlık gösterdi.",
              "Kureyş, savaş sonunda Mekke'ye dönmeyi tercih etti; Medine'ye girmedi. Müslümanlar yaralarını sararak şehitlerini defnetti. Kur'an, bu olaydan sonra Müslümanlara şunu hatırlattı: Gevşemeyin, üzülmeyin; inanıyorsanız üstün gelecek olan sizsiniz. (Âl-i İmrân, 139) Ayrıca emre itaatsizlik ve dünya malına yönelmenin bedeli de açıkça anlatıldı.",
              "Hz. Hamza'nın şehadeti Peygamberimiz (s.a.v.)'i çok üzdü; Hz. Hamza, \"Allah'ın aslanı\" olarak anılırdı. Uhud şehitleri, cenaze namazı kılınarak ve çoğu bulundukları yere defnedilerek uğurlandı. Medine'ye dönüşte kadınlar da yaralıları sarmak için çok çaba gösterdi; Nesîbe (Ümmü Umâre) gibi bazı hanım sahabelerin Peygamberimiz (s.a.v.)'i korumak için gösterdiği cesaret kaynaklarda özellikle anılır.",
              "Uhud, yenilgiden de ders çıkarılabileceğini gösterir. Hata kabul edilmiş, bağışlanma dilenmiş, hemen ertesi gün Hamrâülesed'e çıkılarak moral toparlanmıştır. Başarının sırrı, görevde sabır ve emre bağlılıktır.",
          ],
          "ders": "Görev bilinci ve emre uyum, dünya hırsına kapılmaktan daha değerlidir; hatadan ders alan toplum güçlenir."},
         {"baslik": "Bi'r-i Maûne, Racî' ve Uhud Sonrası", "tarih": "Hicret'in 3-4. yılı",
          "metin": [
              "Uhud'dan sonra Müslümanların zayıfladığını düşünen bazı kabileler Medine'ye ve Müslümanlara karşı cesaretlendi. Bu dönemde yaşananlar, Müslümanlar için yeni bir sınav oldu. Yine de Peygamberimiz (s.a.v.) hem savunma tedbirlerini hem de davet çalışmalarını sürdürdü.",
              "Uhud'un hemen ertesi günü Peygamberimiz (s.a.v.), yaralı olmalarına rağmen savaşa katılanlarla birlikte Hamrâülesed'e kadar düşmanı takibe çıktı. Amaç, Kureyş'e Müslümanların hâlâ ayakta olduğunu göstermek ve geri dönüp Medine'yi basmalarını caydırmaktı. Kur'an bu tutumu övgüyle anar (Âl-i İmrân, 172-173).",
              "Hicretin dördüncü yılının başlarında Racî' olayı yaşandı. Adal ve Kâre kabilelerinden bazı kişiler, İslam öğretecek kişiler gönderilmesini istedi. Gönderilen on kadar sahabeye Huzeyl kolundan Benî Lihyân tuzak kurdu. Bir kısmı şehit edildi; Hubeyb b. Adî ve Zeyd b. Desinne esir alınıp Mekke'de öldürüldü. Hubeyb'in ölüm öncesi iki rekât namaz kıldığı rivayet edilir.",
              "Aynı dönemde Bi'r-i Maûne faciası yaşandı. Necid bölgesinden Âmir b. Mâlik, Peygamberimiz (s.a.v.)'den İslam'ı anlatacak birkaç kişi istedi. Peygamberimiz (s.a.v.) önce çekinse de, o kabilenin himayesini garanti eden kişinin sözüne güvenilerek, çoğu Kur'an okuyucusu yaklaşık yetmiş sahabi gönderildi. Bir kabile liderinin emriyle kabileler onlara saldırdı ve sahabelerin neredeyse tamamı şehit edildi.",
              "Bu acı olaylar Peygamberimiz (s.a.v.)'i derinden üzdü. Rivayete göre bir süre sabah namazında bu kabilelere beddua edecek kadar etkilendi. Ancak Müslümanlar bu olaylara rağmen davet ve diplomasi yolunu kesmedi. Aynı yıl Medine'den Benî Nadîr kabilesinin ayrılmasını gerektiren gelişmeler de yaşandı.",
              "Racî' olayında esir alınan Hubeyb'in karakteri Kureyşlilerin bile dikkatini çekmişti. Ona verilen ölüm kararından önce namaz kılma izni verildi ve o dingin bir şekilde ibadetini bitirdi. Siyer kaynaklarında bu olay, sahabenin imanındaki sebat ve teslimiyetin güzel örneklerinden biri olarak anlatılır. Bi'r-i Maûne şehitleri için ise Peygamberimiz (s.a.v.)'in çok üzüldüğü nakledilir.",
              "Bu süreç Müslümanların hem sabrını hem tevekkülünü sınadı. Güvenle yola çıkanların hıyanetle karşılaşması ağır bir imtihandı; ama dava, kişilerin kaybıyla bitmedi. Sahabe, şehitlerini hatırlayıp yolda devam etti.",
          ],
          "ders": "Acı olaylar karşısında umutsuzluğa kapılmak yerine sabır, tedbir ve yola devam etmek gerekir."},
         {"baslik": "Hendek Savaşı", "tarih": "Hicret'in 5. yılı, Şevval-Zilkade (yaklaşık Mart 627)",
          "metin": [
              "Medine'den çıkarılan bazı Yahudi Benî Nadîr ileri gelenleri Mekke'ye giderek Kureyş'i ve diğer kabileleri Müslümanlara karşı birleşmeye çağırdı. Kureyş, Gatafân ve başka kabilelerden toplanan müttefikler, yaklaşık on bin kişilik büyük bir ordu hâlinde Medine'ye yöneldi. Bu yüzden bu savaşa \"Ahzâb\", yani gruplar savaşı da denir.",
              "Müslümanlar bu kadar büyük bir orduya açık alanda karşı koyamazdı. Rivayete göre Selmân-ı Fârisî, Fars usulüyle şehrin açık tarafına hendek kazılmasını önerdi. Medine'nin diğer yönleri evler, hurmalıklar ve kayalıklarla korunduğu için asıl açık olan kuzey tarafa hendek kazıldı. Peygamberimiz (s.a.v.) de bizzat çalışmaya katıldı. Açlık ve soğukta, karınlarına taş bağlayarak çalışan sahabe, sabrın örneğini gösterdi.",
              "Düşman ordusu hendeğin karşısında konakladı; hendek, onların süvarilerini engelledi. Aralarında Amr b. Abdüvüd gibi bazı cesur savaşçılar hendeği atla geçmeye çalıştılar. Hz. Ali, onlarla karşılaştı ve engelledi. Okçuluk ve nöbet, günlerce sürdü. Müslümanlar kimi zaman namaz vakitlerini bile kaçıracak kadar yoğun bir savunma yaptı.",
              "Bu sırada Medine'deki Benî Kurayza'nın antlaşmayı bozabileceği endişesi Müslümanları çok sıkıntıya soktu. Kur'an bu zor günleri mealen şöyle anlatır: Gözler kaydı, yürekler gırtlağa dayandı. (Ahzâb, 10) Münafıklar korkularını açığa vurdu, müminler ise imanlarını artırdı.",
              "Yaklaşık bir ay süren kuşatmanın sonunda hava bozdu. Şiddetli rüzgâr ve soğuk, düşmanın çadırlarını devirdi, ateşlerini söndürdü. Kur'an bunu Allah'ın gönderdiği bir yardım olarak anar (Ahzâb, 9). Nuaym b. Mes'ûd'un ittifak içinde güvensizlik oluşturan diplomasisi de rivayet edilir. Sonunda ordular dağılarak geri çekildi.",
              "Hendek'in kazılması yaklaşık altı gün gibi kısa bir sürede, rivayete göre on kişilik gruplara bölünerek yapıldı. Bu sırada sahabe sert bir kayaya rastladı; Peygamberimiz (s.a.v.) kazmayı vurunca kayanın kırıldığı, ışık çıktığı ve ilerideki fetihlerin müjdelendiği rivayet edilir. Gerçek zorluk içindeyken bile umudu canlı tutmak, bu dönemin temel özelliğiydi.",
              "Hendek'te geniş çaplı bir meydan savaşı olmadı, ama bu, imanın ve sabrın en büyük sınavlarından biriydi. Peygamberimiz (s.a.v.) zaferin ardından, artık Kureyş'in Müslümanlara saldırması değil, Müslümanların Mekke'ye yürümesi dönemi başlayacağını müjdeledi.",
          ],
          "ders": "Akıllıca tedbir, ortak çalışma ve sabır, en büyük tehdidi bile aşabilir."},
         {"baslik": "Beni Kurayza ve Hendek Sonrası", "tarih": "Hicret'in 5. yılı, Zilkade-Zilhicce",
          "metin": [
              "Hendek'ten çekilen düşman ordusunun ardından Peygamberimiz (s.a.v.) evine döndü. Rivayete göre öğleye doğru Cebrâil (a.s.) gelip Benî Kurayza meselesinin halledilmesi gerektiğini bildirdi. Benî Kurayza, Medine Vesikası'ndaki taahhütlerine rağmen savaşın en zor anında Müslümanlara karşı düşmanla temas kurmuştu.",
              "Müslümanlar Benî Kurayza'nın hisarlarını yaklaşık yirmi beş gün kuşattı. Kuşatma uzayınca Kurayza, eski müttefikleri olan Evs kabilesinden Sa'd b. Muâz'ın hakemliğini kabul ettiklerini söyledi. Sa'd b. Muâz, Hendek'te aldığı bir ok yarasıyla yataktaydı ve getirilerek hüküm vermesi istendi.",
              "Sa'd'ın hükmüne göre savaşçı erkekler cezalandırılacak, kadın ve çocuklar esir sayılacak, malları paylaştırılacaktı. Bu olay, tarih kitaplarında farklı yorumlarla anlatılan hassas bir konudur. Karar, ihanet ve savaş hâlinde yapılan antlaşma ihlali üzerine, o dönemin hukuk anlayışı ve karşı tarafın da kabul ettiği hakem üzerinden verilmiştir. Bu konuyu, tarihî bağlamıyla ele almak gerekir.",
              "Hendek sonrasında Peygamberimiz (s.a.v.) bir tespitte bulundu: Artık Kureyş bize saldıramayacak, biz onlara gideceğiz. Medine'nin güvenliği büyük ölçüde sağlanmıştı. Ahzâb suresindeki aile ve toplum düzenine dair birçok hüküm de bu dönemde indi.",
              "Hz. Sa'd b. Muâz, Hendek'te aldığı yaranın ardından kısa süre sonra vefat etti. Hadis kaynaklarında onun faziletini öven rivayetler vardır. Peygamberimiz (s.a.v.) onun faziletini sık sık anardı.",
              "Hendek sonrası dönem, Müslümanlar için hem rahatlama hem de yeni bir sorumluluk dönemiydi. Ordular dağıldıktan sonra Peygamberimiz (s.a.v.), diplomasiyi ve barışı daha çok gündeme getirmeye başladı. Bir yıl sonra yapılacak Hudeybiye barışı, bu düşüncenin bir sonucuydu. Böylece savaşın yorgunluğundan, sözün ve anlaşmanın gücüne geçiş mümkün oldu.",
              "Hendek ve sonrasında yaşananlar, ahde vefanın ne kadar ciddi bir değer olduğunu gösterir. Bir toplumun huzuru, verilen sözlere bağlılığa dayanır. Müslümanlar için ise bu dönem, güvenli bir Medine'den yeni hedeflere, yani Hudeybiye ve Mekke'nin fethine uzanan yola geçişti.",
          ],
          "ders": "Verilen söze sadakat toplumun güvenliğidir; ihanet ise ağır sonuçlar doğurur."},
         {"baslik": "Hudeybiye Antlaşması", "tarih": "Hicret'in 6. yılı (yaklaşık Mart 628)",
          "metin": [
              "Hendek'ten sonra Medine'de güven ortamı biraz artmıştı. Bu günlerde Peygamberimiz (s.a.v.) bir rüya gördü: Müslümanlar emniyet içinde, başlarını tıraş etmiş ya da saçlarını kısaltmış olarak Mescid-i Haram'a giriyorlardı. Peygamberlerin rüyası boş değildi. Hz. Muhammed, Zilkade ayında umre yapmak üzere yola çıkacağını duyurdu. Kendisiyle birlikte yaklaşık bin dört yüz kişi (rivayetler bin üç yüz ile bin beş yüz arasında değişir) hazırlandı. Kimse savaş malzemesi almadı; yalnızca yolcu kılıçları vardı, ihrama girildi ve kurbanlık develer önden sürüldü.",
              "Mekke'ye yaklaşıldığında Kureyş'in yolu kapatmak için süvari gönderdiği haberi geldi. Peygamberimiz, çatışmadan kaçınmak için yolunu değiştirdi. Mekke'nin hemen yakınındaki Hudeybiye denen yerde devesi Kasvâ çöktü ve kalktımıyordu. Sahabe “Kasvâ inat etti” deyince Peygamberimiz şöyle buyurdu: “Kasvâ inat etmedi, bu onun huyu da değil; onu Fil'i durduran (Allah) durdurdu.” Sonra Kureyş'in, akrabalık bağlarına saygı gösteren her teklifini kabul edeceğini söyledi.",
              "Elçiler gidip geldi. Kureyş adına gelen Urve b. Mes'ud, Müslümanların Peygamberimize gösterdiği saygıyı görünce dönüp halkına bunu anlattı. Peygamberimiz, Mekke'ye elçi olarak Hz. Osman'ı gönderdi. Hz. Osman'ın öldürüldüğü haberi yayılınca Peygamberimiz bir ağacın altında sahabeden biat aldı. Bu biata “Rıdvan Biati” denir. Kur'an bu biatı överek, Allah'ın ağacın altında sana biat eden müminlerden razı olduğunu bildirir (Fetih suresi, 18). Haberin asılsız olduğu anlaşıldı ve Hz. Osman döndü.",
              "Sonunda Kureyş adına Süheyl b. Amr ile bir antlaşma yazıldı. Başlıca maddeler şunlardı: Taraflar on yıl boyunca birbirleriyle savaşmayacaktı; Müslümanlar o yıl umre yapmadan dönecek, ertesi yıl Mekke'ye girip üç gün kalacaktı; Mekke'den Medine'ye sığınan kişi geri verilecek, Medine'den Mekke'ye gideni ise Mekkeliler geri vermeyecekti; kabileler diledikleri tarafla ittifak yapabilecekti. Metin yazılırken Süheyl, “Resûlullah” ifadesine itiraz etti. Hz. Ali bunu silmek istemedi; Peygamberimiz yazıyı kendi eliyle gösterip sildirdi.",
              "Şartların bir kısmı Müslümanlara ağır geldi. Hz. Ömer gibi birçok sahabe üzüldü. Tam o sırada Süheyl'in oğlu Ebû Cendel, zincirleriyle Mekke'den kaçıp geldi ve antlaşma maddesi gereği geri gönderildi. Peygamberimiz sabırla ona, Allah'ın kendisi ve diğer mazlumlar için bir çıkış yolu açacağını söyledi. Sonra sahabeye kurbanlarını kesip tıraş olmalarını emretti. İlk anda tereddüt gösterdiler; eşi Ümmü Seleme'nin tavsiyesiyle Peygamberimiz kendisi kurbanını kesip tıraş oldu ve herkes ona uydu.",
              "Dönüş yolunda Fetih suresi indi: “Biz sana apaçık bir fetih verdik.” Birçokları için bu, antlaşmanın görünüşte bir geri çekilme olduğu halde asıl zaferin barış ortamında geleceğinin müjdesiydi. Gerçekten de savaşın durmasıyla insanlar birbirini tanıdı; Müslümanlar sakin biçimde İslam'ı anlattı ve iki yıl içinde Müslümanların sayısı, daha önceki on yıldan fazla arttı.",
          ],
          "ders": "Barış ve sabır, ilk bakışta kayıp gibi görünen şartları bile büyük bir fetih haline getirebilir."},
         {"baslik": "Hayber ve Devlet Başkanlarına Mektuplar", "tarih": "Hicret'in 7. yılı (yaklaşık 628)",
          "metin": [
              "Hudeybiye'den döndükten kısa süre sonra Peygamberimiz (s.a.v.), Medine'nin kuzeyindeki Hayber'e sefer düzenledi. Hayber, güçlü kalelere sahip bir Yahudi yerleşimiydi ve Hendek'te Medine'ye karşı kurulan ittifakın önemli ortaklarından olmuştu. Burası Müslümanlara karşı yeni bir saldırının üssü olma tehlikesi taşıyordu. Yaklaşık bin dört yüz kişilik ordu yola çıktı ve kaleler tek tek kuşatıldı.",
              "Kuşatma sırasında bazı kaleler uzun süre direndi. Bir gün Peygamberimiz, sancağı, Allah'ı ve Resulü'nü seven, Allah ve Resulü'nün de kendisini sevdiği bir kimseye vereceğini söyledi. Ertesi sabah sahabe merakla bekledi; sancak Hz. Ali'ye verildi ve onun elinde kale fethedildi. Bu olay Buhârî ve Müslim'de geçer. Kaleler teslim olduktan sonra Peygamberimiz yerli halkı yurtlarından sürmedi; toprakları işlemeye devam etmeleri ve ürünün yarısını vermeleri şartıyla anlaşma yapıldı.",
              "Hayber'de rivayete göre bir Yahudi kadın, Peygamberimize zehirli koyun eti ikram etti. Peygamberimiz lokmanın zehirli olduğunu anlayıp yemeyi bıraktı. Bu zehirden etkilendiği ve ömrünün son günlerinde onun izini hissettiği bazı rivayetlerde belirtilir. Bu sefer sırasında, Habeşistan'da yıllarca kalan Hz. Cafer ve arkadaşları da Medine'ye döndü; Peygamberimiz Hz. Cafer'e sarılıp “Hangisine daha çok sevindiğimi bilmiyorum, Hayber'in fethine mi, Cafer'in gelişine mi” buyurdu.",
              "Hudeybiye'nin sağladığı sükûnet sayesinde, Peygamberimiz davetin Arap Yarımadası'nın dışına da ulaşmasını istedi. Çevredeki hükümdarlara mektuplar yazdırdı. Bu mektuplar mühürle mühürlenirdi; mührün üzerinde üç satır halinde “Muhammed – Resûl – Allah” yazılıydı. Mektuplar, sade bir üslupla onları tek olan Allah'a imana davet ediyor, kabul etmezlerse halkın günahının onların boynuna olacağını hatırlatıyordu. Mektuplarda sıkça Âl-i İmrân suresinin 64. ayetine yer verilir: “Ey Ehl-i kitap, bizimle sizin aranızda ortak olan bir söze gelin.”",
              "Mektuplar çeşitli devlet başkanlarına gitti: Habeş Necâşîsi'ne, Bizans İmparatoru Herakleios'a (Dıhye b. Halîfe aracılığıyla), İran Kisrası'na (Abdullah b. Huzâfe ile), Mısır Mukavkıs'ına (Hâtıb b. Ebî Beltea ile) ve başkalarına. Herakleios, o sırada Şam'da bulunan Ebû Süfyân'ı çağırıp Peygamberimiz hakkında sorular sordu; Ebû Süfyân'ın doğru cevapları karşısında Hz. Muhammed'in sözlerindeki sadeliği ve dürüstlüğü takdir etti. Buhârî'de bu konuşma ayrıntılı anlatılır. Mısır hükümdarı nazik cevap verip hediyeler gönderdi. İran Kisrası ise mektubu yırtmıştı.",
              "Mektuplara verilen cevaplar farklı oldu; ama İslam'ın artık yalnızca bir şehrin değil, bütün insanlığın davası olduğu açıkça ilan edilmişti.",
          ],
          "ders": "Hak davet, sabırla ve güzellikle herkese ulaştırılmalı; sonuç ise Allah'a aittir."},
         {"baslik": "Umretü'l-Kazâ ve Mûte Savaşı", "tarih": "Hicret'in 7. ve 8. yılları (yaklaşık 629)",
          "metin": [
              "Hudeybiye Antlaşması gereği Müslümanlar ertesi yıl, Zilkade ayında umre için Mekke'ye gitti. Bu umreye “Umretü'l-Kazâ” (yerine getirilen umre) denir. Yaklaşık iki bin kişi Peygamberimizle birlikte yola çıktı. Üç günlük süre boyunca Kureyş'in önde gelenleri şehri boşaltıp çevredeki tepelere çıktı. Müslümanlar Kâbe'yi tavaf etti, Safa ile Merve arasında sa'y yaptı. Yıllar sonra kavuştukları Mekke'de kimse kimseye zarar vermedi; bu tutum, Mekkelilerin kalbinde derin bir iz bıraktı.",
              "Bu sırada Peygamberimiz, Hz. Meymûne ile evlendi. Mekkelilerin önde gelenlerinden bazılarının kalbi yumuşadı. Üç gün dolunca Müslümanlar ahde vefa göstererek Mekke'den ayrıldı. Kısa süre sonra Halid b. Velid, Amr b. As ve Osman b. Talha gibi Kureyş'in tanınmış isimleri Medine'ye gelip Müslüman oldular.",
              "Aynı yılın sonlarında, Hicret'in 8. yılında, Mûte olayı yaşandı. Peygamberimiz, Busrâ hükümdarına bir mektup götüren elçi Hâris b. Umeyr'i yolda Gassânî bir kabile reisi öldürmüştü. Elçilerin dokunulmazlığı bütün dünyada kabul gören bir ilkeydi; bu cinayet hem ağır bir saldırı hem de bölgeye karşı bir tehdit anlamına geliyordu. Peygamberimiz üç bin kişilik bir ordu hazırladı ve komutanlığını Zeyd b. Hârise'ye verdi. “Zeyd şehit olursa Cafer, Cafer şehit olursa Abdullah b. Revâha komuta etsin” buyurdu.",
              "Müslüman ordu, Şam sınırında Mûte'de çok daha büyük bir Bizans ve müttefiki Arap kuvvetiyle karşılaştı. Rivayetlere göre düşman sayısı yüz binlerle ifade edilir; bu rakam kesin değildir ama büyük bir sayısal üstünlük olduğu kesindir. Üç komutan sırasıyla savaşırken şehit düştü. Hz. Cafer'in sancağı tutarken iki kolunun kesildiği, vücudunda çok sayıda yara bulunduğu aktarılır. Peygamberimiz, daha haber gelmeden Medine'de bu olayı sahabeye anlattı ve gözleri yaşardı (Buhârî).",
              "Orduda sancağı Halid b. Velid aldı. Halid, savaş düzenini değiştirip ordusunu akıllıca geri çekti. Müslümanların büyük kaybı önlendi ve ordu Medine'ye döndü. Peygamberimiz Halid için “Allah'ın kılıçlarından bir kılıç” ifadesini kullandı (Buhârî). Bu seferin ardından Bizans'la ilişkiler yeni bir aşamaya girdi; Tebük seferinin zemini hazırlandı.",
          ],
          "ders": "Verilen sözün arkasında durmak, hem barışı hem de insanların kalbini kazandırır."},
         {"baslik": "Mekke'nin Fethi", "tarih": "Hicret'in 8. yılı, Ramazan (yaklaşık Ocak 630)",
          "metin": [
              "Hudeybiye Antlaşması'na göre kabileler taraf seçebiliyordu. Huzâa kabilesi Müslümanların yanında, Beni Bekir ise Kureyş'in yanında yer almıştı. Beni Bekir bir gece Huzâa'ya saldırdı; Kureyş'ten bazıları da onlara silah vererek destek oldu. Bu, antlaşmanın ihlaliydi. Huzâalılar Medine'ye gelip yardım istedi. Peygamberimiz (s.a.v.) bu ihlalin giderilmesini istedi; Kureyş bunu kabul etmeyince ve sonradan pişman olup Ebû Süfyân'ı antlaşmayı yenilemek için gönderse de olumlu sonuç alınamadı.",
              "Peygamberimiz, mümkün olduğunca kan dökülmeden Mekke'ye girmek için büyük bir hazırlık yaptı. Yaklaşık on bin kişilik ordu Ramazan'da Medine'den ayrıldı. Mekke'ye yakın Merrüzzahrân'da konakladığında her bir kişi ayrı bir ateş yaktı; Mekkeliler bu kadar büyük bir ordu karşısında direnmenin anlamsız olduğunu anladı. Gece keşfe çıkan Ebû Süfyân, Hz. Abbas'ın yardımıyla Peygamberimizin huzuruna getirildi ve Müslüman oldu. Peygamberimiz, “Kim Ebû Süfyân'ın evine girerse güvendedir; kim evine kapanırsa güvendedir; kim Mescid-i Haram'a girerse güvendedir” diye ilan ettirdi.",
              "Ordu dört koldan Mekke'ye girdi; kısa bir yerde çok küçük bir çatışma oldu ve şehir büyük ölçüde kansız ele geçirildi. Peygamberimiz devesinin üzerinde, Allah'a şükürle başını o kadar eğdi ki sakalı neredeyse devenin semerine değiyordu (rivayet). Fetih suresini okuyarak şehre girdi. Kâbe'yi tavaf ettikten sonra çevresindeki putları, “Hak geldi, bâtıl yok oldu; bâtıl zaten yok olmaya mahkûmdur” (İsrâ, 81) ayetini okuyarak yıktırdı. Hz. Bilal Kâbe'nin üzerinde ezan okudu.",
              "Kâbe'nin anahtarı Osman b. Talha'da kaldı; Peygamberimiz anahtarı ona iade etti. Şehrin eski düşmanları, yıllarca kendilerine eziyet eden insanların karşısında ne olacağını bekliyordu. İbn İshak'ın rivayetine göre Peygamberimiz onlara, “Ey Kureyş topluluğu, benim size ne yapacağımı sanıyorsunuz?” diye sordu. “İyilik, çünkü sen cömert bir kardeşsin, cömert bir kardeşin oğlusun” dediler. O da, “Gidiniz, hepiniz serbestsiniz” karşılığını verdi.",
              "Af, genel bir esasken yalnızca bazı ağır suçlular istisna tutuldu; onların da pek çoğu sonradan bağışlandı. Ebû Cehil'in oğlu İkrime ve Safvân b. Ümeyye gibi eski düşmanlar da affedildi ve Müslüman oldu. Peygamberimiz Mekke'de yaklaşık on beş gün kaldı; insanlara İslam'ı öğretmek için görevliler bıraktı ve sonra Medine'ye döndü.",
              "Mekke, yıllar önce Peygamberimizi çıkaran şehir, artık onu rahmetle karşılıyordu.",
          ],
          "ders": "Gücün zirvesinde affetmek, gerçek büyüklüğün ve merhametin en güzel ifadesidir."},
         {"baslik": "Huneyn ve Tâif Kuşatması", "tarih": "Hicret'in 8. yılı, Şevval (yaklaşık Ocak-Şubat 630)",
          "metin": [
              "Mekke'nin fethinden sonra Mekke'nin doğusunda yaşayan güçlü Hevâzin ve Sakîf kabileleri, Müslümanlara karşı birleşti. Komutanları Mâlik b. Avf, askerlerinin ailelerini ve sürülerini de savaşa getirtmişti; böylece kimsenin kaçmayacağını sandı. Peygamberimiz (s.a.v.) bu haberi alınca, Mekke'den ve Medine'den oluşan yaklaşık on iki bin kişilik orduyla yola çıktı. Bu, Müslümanların o güne kadar topladığı en büyük ordu idi.",
              "Ordudaki bazı kişiler “Bugün sayıca az kalmayız” dedi. Kur'an bu ruh haline dikkat çeker: Allah, Huneyn günü sayınızın çokluğu sizi şımarttı, ama bu size bir fayda sağlamadı; yer, genişliğine rağmen size dar geldi, sonra sırtınızı dönüp kaçtınız (Tevbe suresi, 25). Sabaha karşı Huneyn vadisinde, düşman okçuları dar geçitlerde pusu kurmuştu. Ani ok yağmuru karşısında ordunun önünde yer alan birlikler dağıldı.",
              "Bu karışıklıkta Peygamberimiz yerinden ayrılmadı. Dönüp kaçmak yerine, “Ben Peygamberim, bunda yalan yok; ben Abdülmuttalib'in torunuyum” diyerek düşmana doğru ilerledi (Buhârî). Amcası Abbas'a, sesi gür olduğu için sahabeyi çağırmasını söyledi. Çağrıyı duyan sahabe toplandı ve karşı saldırı başladı. Kur'an, Allah'ın Resulü'nün ve müminlerin üzerine huzur indirdiğini, görmediğiniz ordular gönderdiğini bildirir (Tevbe, 26). Savaş Müslümanların lehine sonuçlandı.",
              "Çok sayıda ganimet ve esir ele geçirildi. Peygamberimiz, Mekke'ye yeni Müslüman olan, kalpleri İslam'a ısındırılması gereken kimselere ganimetten cömert pay verdi. Ensar'dan bazıları bundan gönülleri incinerek bir şeyler söyledi. Peygamberimiz onları bir araya toplayıp, insanların deve ve koyun götürdüğünü, kendilerinin ise Peygamber'i evlerine götürdüklerini hatırlattı (Buhârî, Müslim). Ensar gözyaşlarına boğuldu ve razı oldu. Kısa süre sonra Hevâzin heyeti gelip Müslüman oldu; esirler ailelerine iade edildi.",
              "Bozguna uğrayan Sakîf kabilesi Tâif şehrindeki surların içine çekilmişti. Peygamberimiz şehri bir süre kuşattı. Kuşatma yaklaşık yirmi gün sürdü; surlar aşılamadı. Peygamberimiz, daha fazla can kaybı olmaması için kuşatmayı kaldırdı. Sahabe, Tâiflilere beddua etmesini isteyince, “Allah'ım, Sakîf'e hidayet ver ve onları bize getir” diye dua etti (Tirmizî).",
              "Bu dua kısa sürede kabul oldu: Ertesi yıl Tâif heyeti Medine'ye geldi ve şehir barış içinde Müslüman oldu.",
          ],
          "ders": "Kalabalık, güç değildir; asıl güç Allah'a güvenmek, sabır ve disiplindir."},
         {"baslik": "Heyetler Yılı", "tarih": "Hicret'in 9. yılı (yaklaşık 630-631)",
          "metin": [
              "Mekke'nin fethinden sonra Arap Yarımadası'nda çok önemli bir değişim yaşandı. Kureyş'in İslam'a girmesi, diğer kabileler için büyük bir işaretti; çünkü Kureyş, Kâbe'nin hizmetini yürüten ve Arapların saygı duyduğu kabileydi. Böylece yarımadanın dört bir yanından kabileler heyetler halinde Medine'ye gelmeye başladı. Bu sebeple Hicret'in 9. yılına “Senetü'l-Vüfûd”, yani “Heyetler Yılı” denir. Bu heyetlerden bir kısmı Müslüman olmak, bir kısmı anlaşma yapmak için geliyordu.",
              "Peygamberimiz (s.a.v.), heyetleri Mescid-i Nebevî'de ağırladı; gelenlerin konaklaması ve ihtiyaçları için özel ilgi gösterdi. Onların örf ve âdetlerine saygı göstererek konuştu; kabile büyüklerini ismine ve payesine uygun şekilde karşıladı. Medine, İslam'ı öğrenmek isteyenlerin okuluna dönüştü. Heyetler memleketlerine dönerken yanlarında Kur'an öğretecek kişiler ve İslam'ı anlatacak öğretmenler gönderildi.",
              "Heyetlerden biri de Necrân Hristiyanları idi. Yaklaşık altmış kişilik bu grup, Medine'ye gelip Peygamberimizle uzun uzun dinî konularda konuştu. İbn İshak'a göre Mescid-i Nebevî'de ibadet vakitleri geldiğinde onlara da kendi ibadetlerini yapmaları için yer verildi. Tartışma, Hz. İsa'nın mahiyeti üzerine yoğunlaşınca Âl-i İmrân suresinin ilgili ayetleri indi. Allah'ın katında İsa'nın durumu, Âdem'in durumu gibidir; onu topraktan yarattı sonra ona “ol” dedi ve oldu (Âl-i İmrân, 59). Sonunda Necrânlılar cizye ödemek karşılığında dinlerinde ve can-mal güvenliğinde kalmak üzere anlaşma yaptı.",
              "Bu yıl Peygamberimiz, Hz. Ebû Bekir'i hac emiri olarak Mekke'ye gönderdi. Daha sonra Tevbe suresinin ilk ayetleri indi; bu ayetler müşriklerle yapılan antlaşmaların durumunu bildiriyordu. Peygamberimiz, bu ayetleri hac sırasında halka okuması için Hz. Ali'yi gönderdi. Bu görevle, artık Kâbe'ye çıplak tavaf yapılmayacağı ve müşriklerin hac yapmayacağı da ilan edildi.",
              "Yemen'e Hz. Muaz b. Cebel ve Ebû Mûsâ el-Eş'arî gönderildi. Peygamberimiz Hz. Muaz'a, insanlara kolaylık göstermelerini, zorlaştırmamalarını, müjdeleyip nefret ettirmemelerini tembihledi (Buhârî, Müslim). Böylece İslam, kılıçla değil; öğretmenlerin ahlâkı, kolaylık ve güzel örneklik sayesinde yayıldı.",
              "Bu yılın sonunda yarımadanın büyük bölümü İslam'ın siyasî ve manevî otoritesini kabul etmişti.",
          ],
          "ders": "İnsanlar baskıyla değil, güzel ahlâk ve kolaylıkla İslam'a yaklaşır."},
         {"baslik": "Peygamberimizin Aile Hayatı", "tarih": "Hz. Muhammed'in (s.a.v.) evlilikleri ve çocukları",
          "metin": [
              "Peygamberimiz (s.a.v.) yirmi beş yaşında, Mekke'nin saygın ve iş kadını olan Hz. Hatice ile evlendi. Hz. Hatice, rivayete göre kendisinden yaşça büyüktü. Bu evlilik yaklaşık yirmi beş yıl sürdü. Vahiy geldiği zaman onu ilk destekleyen ve ilk iman eden kişi oldu. Mal ve canıyla Peygamberimizin yanında durdu. Peygamberimizin çocuklarının İbrahim dışındakileri hep ondandı: Kâsım, Zeynep, Rukiyye, Ümmü Gülsüm, Fâtıma ve (rivayete göre) Abdullah. Oğulları küçük yaşta vefat etti.",
              "Hz. Hatice'nin vefatından sonra Peygamberimiz Hz. Sevde ile evlendi. Ardından Hz. Ebû Bekir'in kızı Hz. Âişe ile nikâhlandı. Hicret'ten sonra Hz. Hafsa (Hz. Ömer'in kızı), Hz. Zeynep bint Huzeyme, Hz. Ümmü Seleme, Hz. Zeynep bint Cahş, Hz. Cüveyriye, Hz. Ümmü Habîbe, Hz. Safiyye ve Hz. Meymûne ile evlendi. Bu evliliklerin her birinde farklı sebepler vardı: Bazıları şehit sahabilerin dul bırakıp gittiği hanımlara sahip çıkmak, bazıları kabileler arasında barış ve kardeşlik kurmak, bazıları ise Câhiliye âdetlerini kaldıracak hukuki örnekler vermekti.",
              "Kur'an, Peygamberimizin hanımlarını “müminlerin anneleri” diye anar (Ahzâb, 6) ve onlara özel sorumluluklar yükler. Hanımlarına, dünyayı mı yoksa Allah'ı ve Resulü'nü mü seçeceklerini sorduğunda hepsi ikincisini tercih etti (Ahzâb, 28-29). Hz. Âişe, ilmiyle tanınan, hadis rivayet eden ve ümmete fıkıh öğreten bir hanım olarak öne çıktı.",
              "Peygamberimiz eşlerine hep nazik davrandı: “Sizin en hayırlınız, ailesine karşı en hayırlı olanınızdır; ben de ailesine karşı sizin en hayırlınızım” buyurdu (Tirmizî). Hz. Âişe'nin anlattığına göre evde ailesinin işlerine yardım eder, elbisesini yamar, ayakkabısını onarır, ezan okununca namaza kalkardı (Buhârî). Hz. Âişe ile koşu yarışı yaptığı da rivayet edilir (Ebû Dâvûd).",
              "Kızı Fâtıma'yı çok severdi; onu gelince ayağa kalkar, öper ve yerine oturturdu (Ebû Dâvûd, Tirmizî). Fâtıma, Hz. Ali ile evlendi; torunları Hasan ve Hüseyin, Peygamberimizin sevgi ve ilgisini gördü. Rukiyye ve Ümmü Gülsüm Hz. Osman ile, Zeynep ise Ebu'l-Âs ile evlenmişti. Hz. Mâriye'den doğan oğlu İbrahim, bir buçuk yaşında vefat etti. Peygamberimiz bu acıda gözyaşı döküp, “Göz yaşarır, kalp hüzünlenir; ama biz Rabbimizi hoşnut edecek sözden başkasını söylemeyiz” buyurdu (Buhârî).",
              "Peygamberimizin evi sade ama merhametle dolu bir yuvaydı. Bu yuva, bütün aileler için örnek oldu.",
          ],
          "ders": "Güçlü bir aile, saygı, merhamet ve güzel ahlâkla kurulan yuvadır."},
         {"baslik": "Tebük Seferi", "tarih": "Hicret'in 9. yılı, Recep (yaklaşık Ekim 630)",
          "metin": [
              "Mûte'de karşılaşılan Bizans kuvvetlerinin Müslümanlara karşı yeni bir saldırı hazırladığı haberi Medine'ye ulaştı. Peygamberimiz (s.a.v.), çok zor bir dönemde sefer kararı aldı: Mevsim aşırı sıcaktı, yol uzundu, kıtlık vardı ve hurmalar toplanma zamanına gelmişti. Bu yüzden sefere “Usre Ordusu”, yani zorluk ordusu denir. Genellikle seferlere yönünü söylemeyen Peygamberimiz bu sefer, işin zor olduğunu bildirerek hedefi açıkladı.",
              "Müslümanlar büyük fedakârlık gösterdi. Hz. Osman'ın büyük bir ordunun donanımını karşıladığı, Hz. Ebû Bekir'in rivayete göre malının tamamını getirdiği, Hz. Ömer'in malının yarısını verdiği aktarılır. Kadınlar takılarını bağışladı. Binecek bulamadığı için sefere katılamayan ve “ağlayanlar” anlamında “Bekkâîn” denen sahabîlerin hâli ise Kur'an'da anılır: Gözleri yaşla dolarak, harcayacak bir şey bulamadıkları için dönüp gittiler (Tevbe, 92).",
              "Yaklaşık otuz bin kişilik ordu yola çıktı. Münafıklar çeşitli bahanelerle geride kaldı ve sefere çıkanlarla alay etti. Peygamberimiz Medine'de Hz. Ali'yi yerine bıraktı; bazı münafıkların dedikodusu üzerine Hz. Ali üzüldü. Peygamberimiz ona, “Sen bana, Hârûn'un Mûsâ'ya olduğu gibi (bir yardımcısın)” buyurdu (Buhârî, Müslim). Yolda Semûd kavminin yurdu olan Hicr bölgesinden geçerken, Peygamberimiz azaba uğramış bu kavmin yurduna ağlayarak girilmesini, aksi halde hiç girilmemesini öğütledi (Buhârî).",
              "Ordu Tebük'e ulaştığında Bizans ordusu ortada yoktu; çatışma yaşanmadı. Peygamberimiz yirmi güne yakın orada kaldı. Çevredeki Eyle (Akabe), Ceryâ ve Ezruh gibi yerlerin yöneticileri ile antlaşmalar yapıldı. Halid b. Velid Dûmetü'l-Cendel'e gönderildi ve oranın reisi ile anlaşma sağlandı. Böylece Müslümanların kuzey sınırı güvence altına alındı.",
              "Seferin sonunda sebepsiz geri kalanların hesabı görüldü. Kâ'b b. Mâlik ve iki arkadaşı, bahane uydurmayıp doğruyu söyledi. Peygamberimiz onlarla konuşmayı bıraktı ve halk da onlara kırk gün, ardından eşlerinden uzaklaşmalarıyla birlikte elli gün boyunca selam vermedi. Allah onların tevbesini kabul etti (Tevbe, 118). Kâ'b, doğruluğunun kendisini kurtardığını söylerdi.",
              "Münafıkların Müslümanlara zarar vermek için yaptığı Mescid-i Dırâr da bu seferin dönüşünde yıktırıldı (Tevbe, 107).",
          ],
          "ders": "Zorluk anında gösterilen fedakârlık ve doğruluk, bir müminin gerçek imtihanını verir."},
         {"baslik": "Veda Haccı ve Veda Hutbesi", "tarih": "Hicret'in 10. yılı (yaklaşık Mart 632)",
          "metin": [
              "Hicret'in 10. yılında Peygamberimiz (s.a.v.) hacca gideceğini duyurdu. Arap Yarımadası'nın her yerinden büyük kalabalıklar Medine'ye gelip ona katıldı; hacıların sayısının kesin rakamı bilinmez, rivayetlerde doksan binden yüz yirmi bine kadar sayılar geçer. Zilkade'nin sonlarında yola çıkıldı. Bu, Peygamberimizin yaptığı tek hacdır ve bu sebeple “Veda Haccı” diye anılır; çünkü kısa süre sonra vefat etti.",
              "Peygamberimiz hac ibadetlerinin her adımını sahabeye bizzat uygulayarak öğretti ve “Hac menâsikinizi benden alın” buyurdu (Müslim). Arefe günü Arafat'ta, Urane vadisinde bir hutbe verdi. Bu hutbe Cabir b. Abdullah'ın uzun rivayetinde (Müslim) ve diğer kaynaklarda ayrıntılı geçer. Sesi arka saflara ulaşsın diye bazı sahabeler cümleleri tekrar ederek duyurdu.",
              "Hutbede şu temel ilkeler yer aldı: “Kanlarınız ve mallarınız, bu günün, bu ayın ve bu şehrin haramlığı gibi birbirinize haramdır.” Câhiliye döneminin kan davaları ve faizi kaldırıldı. Kadınlar hakkında Allah'tan korkulması, onlara iyi davranılması vasiyet edildi. Peygamberimiz, “Size, sarıldığınız müddetçe asla sapmayacağınız bir şey bırakıyorum: Allah'ın Kitabı” dedi (Müslim). Ayrıca, bir Arap'ın Arap olmayana, bir beyazın siyaha üstünlüğü olmadığını, üstünlüğün ancak takvâ ile olduğunu bildirdi (Ahmed b. Hanbel).",
              "Hutbenin sonunda kalabalığa, “Tebliğ ettim mi?” diye sordu. Herkes “Evet” dedi. Peygamberimiz parmağını göğe kaldırıp, “Allah'ım, şahit ol” buyurdu. Aynı gün Arafat'ta Mâide suresinin şu ayeti indi: “Bugün sizin için dininizi kemale erdirdim, size olan nimetimi tamamladım ve size din olarak İslam'ı seçtim” (Mâide, 3).",
              "Peygamberimiz Müzdelife'ye geçti, sonra Mine'de şeytan taşlamayı yaptı, kurbanlarını kesti ve tıraş oldu. Hac menasiki tamamlanınca Mekke'ye gidip tavaf yaptı. Kurban olarak yaklaşık altmış üç deve kestiği, kalanını Hz. Ali'nin kestiği rivayet edilir. Sonra Medine'ye döndü.",
              "Veda Hutbesi, sadece o günün insanlarına değil, bütün insanlığa insan hakları, adalet, eşitlik ve kardeşlik üzerine bırakılmış evrensel bir vasiyettir.",
          ],
          "ders": "İnsanlar arasındaki gerçek üstünlük soy ve servette değil, takvâda ve güzel ahlâktadır."},
         {"baslik": "Son Günler ve Vefat", "tarih": "Hicret'in 11. yılı (yaklaşık Haziran 632)",
          "metin": [
              "Veda Haccı'ndan sonra Peygamberimiz (s.a.v.) Medine'de, Bizans sınırına gönderilecek ordunun hazırlıklarıyla ilgilendi. Komutan olarak genç Üsâme b. Zeyd'i seçti; babası Zeyd, Mûte'de şehit olmuştu. Bu sıralarda Uhud şehitlerinin kabrini ziyaret etti, onlara dua etti. Mescidde yaptığı konuşmada, Allah'ın bir kulunu dünya ile kendi katındakiler arasında serbest bıraktığını, o kulun Allah katındakini seçtiğini söyledi. Bunu yalnızca Hz. Ebû Bekir anlayıp ağladı (Buhârî).",
              "Safer ayının sonlarına doğru Peygamberimizin baş ağrısı ve ateşle başlayan hastalığı ağırlaştı. Eşlerinden izin alarak Hz. Âişe'nin odasına yerleşti. Hasta olmasına rağmen bir süre namazı kıldırmaya devam etti. Artık mescide çıkamayacak hale geldiğinde, “Ebû Bekir'e söyleyin, insanlara namaz kıldırsın” buyurdu (Buhârî, Müslim). Hz. Âişe, babasının yumuşak kalpli olduğunu, ağlamaktan okuyamayacağını söyleyerek itiraz ettiyse de Peygamberimiz emrini tekrarladı.",
              "Vefatından birkaç gün önce Peygamberimiz sahabeyi uyardı; Yahudi ve Hristiyanların peygamberlerinin kabirlerini mescit edindiğini hatırlatıp bunun yapılmamasını istedi (Buhârî). Ayrıca “Namaz, namaz ve elinizin altındakiler (köle, hizmetçi ve zayıflar)” diye vasiyet etti. Pazartesi sabahı, hafiflediği bir anda perdeyi kaldırıp, Hz. Ebû Bekir'in imamlığıyla namaz kılan sahabeye bakıp gülümsedi. Sahabe sevinçten namazı bozacak oldu; Peygamberimiz işaretle namazlarına devam etmelerini söyledi (Buhârî).",
              "O gün öğleye doğru, başı Hz. Âişe'nin göğsünde, Rabbine kavuştu. Rivayetlere göre son sözlerinden biri “Er-Rafîku'l-A'lâ” (en yüce dost) idi (Buhârî, Müslim). Bu, Hicret'in 11. yılı Rebîülevvel ayında, Pazartesi günüydü; yaklaşık altmış üç yaşındaydı. Haber Medine'ye yayılınca büyük bir sarsıntı oldu. Hz. Ömer kılıcını çekip Peygamber'in ölmediğini söyleyerek halkı uyarmaya çalıştı.",
              "Hz. Ebû Bekir gelip Peygamberimizin yanına girdi, alnından öptü ve çıkıp halka şu hitabı yaptı: “Kim Muhammed'e tapıyorsa bilsin ki Muhammed ölmüştür; kim Allah'a tapıyorsa bilsin ki Allah diridir, ölmez.” Sonra Âl-i İmrân suresinin 144. ayetini okudu: Muhammed ancak bir peygamberdir; ondan önce de peygamberler gelip geçmiştir (Buhârî). Hz. Ömer bu ayeti duyunca ayakları üstünde duramadı.",
              "Peygamberimiz, vefat ettiği odada, Hz. Âişe'nin evinde defnedildi. Ailesinden ve sahabeden bir grup onu yıkadı, üç beyaz kefene sardı. Cenaze namazını sahabe gruplar halinde kıldı. Geride dünyalık olarak neredeyse hiçbir şey bırakmamıştı; zırhı bile bir Yahudi'ye rehindi (Buhârî).",
          ],
          "ders": "Peygamberimiz ümmetine Kur'an ve güzel örneklik bırakarak göçtü; asıl miras da budur."},
         {"baslik": "Peygamberimizin Ahlâkı ve Mirası", "tarih": "Ahlâkı, ümmete bıraktıkları",
          "metin": [
              "Kur'an, Peygamberimiz (s.a.v.) hakkında, “Sen elbette büyük bir ahlâk üzerindesin” buyurur (Kalem, 4). Yine Kur'an, Allah'ın Resulü'nde sizin için güzel bir örnek vardır diye bildirir (Ahzâb, 21). Hz. Âişe'ye Peygamberimizin ahlâkı sorulduğunda, “Onun ahlâkı Kur'an idi” cevabını vermiştir (Müslim). Peygamberimiz de, “Ben güzel ahlâkı tamamlamak için gönderildim” buyurmuştur (Muvatta, Ahmed b. Hanbel).",
              "Hz. Enes, on yıl boyunca Peygamberimize hizmet etti ve bu sürede kendisine hiç “of” demediğini, “niçin yaptın?” veya “neden yapmadın?” diye çıkışmadığını anlatır (Buhârî, Müslim). Hz. Âişe, Peygamberimizin kendisine yapılan bir kötülükten dolayı hiçbir zaman şahsi intikam almadığını, ancak Allah'ın yasaklarının çiğnenmesi halinde hesap sorduğunu aktarır (Buhârî, Müslim).",
              "Peygamberimiz çok cömertti. İbn Abbas'ın anlattığına göre, en cömert insandı ve Ramazan'da Cebrail ile buluştuğu zaman esen rüzgâr gibi cömert olurdu (Buhârî). “Yarım hurma ile de olsa cehennemden korunun” buyurur, kendisi ise yoksul bir hayat yaşardı. Çocuklara selam verir, onlarla şakalaşır, torunlarını omzunda taşırdı. Hayvanlara merhamet etmeyi emrederdi; “Yeryüzündekilere merhamet edin ki gökteki size merhamet etsin” buyurmuştur (Ebû Dâvûd, Tirmizî).",
              "Komşu hakkına büyük önem verdi; “Komşusu aç iken tok yatan bizden değildir” hadisi bu yaklaşımı anlatır (Ahmed b. Hanbel, Taberânî). Doğruluğu ile Mekke'de daha peygamberlikten önce “el-Emîn” (güvenilir) diye anıldı. Kendi elbisesini yamar, koyununu sağar, mescidin inşasında sahabeyle birlikte taş taşırdı. Mütevazı bir kişiydi; “Beni, Hristiyanların Meryem oğlu İsa'yı aştıkları gibi övmeyin; ben ancak kuluyum, bana Allah'ın kulu ve Resulü deyin” buyurmuştur (Buhârî).",
              "Peygamberimizin asıl mirası, Allah'ın Kitabı Kur'an ve onun hayatından oluşan sünnettir. Bir hadisinde, “Size iki şey bırakıyorum, bunlara sarıldığınız sürece sapmazsınız: Allah'ın Kitabı ve Peygamberi'nin sünneti” buyurmuştur (Muvatta). Kur'an ise onu “âlemlere rahmet” olarak tanıtır (Enbiyâ, 107).",
              "Bugün de milyonlarca insan, onun gösterdiği adalet, merhamet, doğruluk ve kardeşlik yolunu kendi hayatında yaşatmaya çalışır.",
          ],
          "ders": "Peygamberimizi sevmek, onun güzel ahlâkını hayatımıza taşımakla gerçek olur."},
     ]},
]


# ---------- Hayâtü's-Sahâbe (menüden seçilen sahâbî sayfaları; yeni sahâbî eklemek için "sayfalar" listesine eleman ekleyin) ----------
SAHABE = [
    {"id": "sahabe", "ad": "Hayâtü's-Sahâbe", "emoji": "🌟", "alt": "Sahâbenin hayatından sayfalar",
     "tanitim": "Peygamberimizin (s.a.v.) yetiştirdiği sahâbe nesli: erkek ve kadın sahâbîlerin hayatı, erdemleri ve bıraktığı örnekler. Menüden bir sahâbî seçin.",
     "sayfalar": [
         {"baslik": "Hz. Ebû Bekir es-Sıddîk", "tarih": "Vefat: 13/634; “es-Sıddîk”; Aşere-i Mübeşşere’den; ilk halife",
          "metin": [
              "Hz. Ebû Bekir (r.a.), asıl adıyla Abdullah b. Ebî Kuhâfe, Mekke’de Kureyş’in Teym koluna mensuptu. Dürüstlüğü, yumuşak huyu ve ticaretteki güvenilirliğiyle tanınan bir tüccardı. Peygamberimizle (s.a.v.) peygamberliğinden önce de arkadaştı; bu yüzden onun doğruluğuna en yakından şahit olanlardan biriydi.",
              "Peygamberimiz (s.a.v.) İslâm’ı tebliğ etmeye başladığında Hz. Ebû Bekir hiç tereddüt göstermeden iman etti. Erkekler arasında ilk Müslüman olanlardan biri sayılır. İmanıyla yetinmedi; Mekke’de işkence gören köleleri satın alarak azat etti. Bunlar arasında Hz. Bilâl de vardı. Servetini baştan sona İslâm davasına adadı.",
              "İsrâ ve Mi’râc olayı anlatıldığında müşrikler alay etmiş, bazıları Hz. Ebû Bekir’e gidip “Arkadaşının söylediğine ne dersin?” demişti. O, “Eğer söylediyse doğru söylemiştir” karşılığını verdi. Rivayete göre “es-Sıddîk” lakabı bu tasdikinden dolayı onunla anılır hâle geldi.",
              "Hicret yolculuğunda Peygamberimizin tek yol arkadaşı oydu. Sevr Mağarası’nda takipçiler mağaranın ağzına kadar geldiğinde endişelendi; Peygamberimiz ona “Üzülme, Allah bizimle beraberdir” dedi (Tevbe, 40). Bu ayet, onun Peygamber’le arkadaşlığını Kur’an’da ölümsüzleştirmiştir. Medine’de Bedir, Uhud, Hendek ve diğer bütün savaşlarda Peygamberimizin yanında yer aldı.",
              "Tebük Seferi için maddî yardım istendiğinde Hz. Ebû Bekir malının tamamını getirdi. Peygamberimiz “Ailene ne bıraktın?” diye sorunca, “Allah’ı ve Resûlünü bıraktım” cevabını verdi (Tirmizî). Peygamberimiz bir hadislerinde, ümmetinden bir dost edinecek olsa Ebû Bekir’i edineceğini söylemiştir (Buhârî).",
              "Peygamberimizin vefatı sahâbîleri derin bir şaşkınlığa düşürdüğünde Hz. Ebû Bekir sükûnetini korudu ve “Kim Muhammed’e tapıyorsa bilsin ki Muhammed ölmüştür; kim Allah’a tapıyorsa bilsin ki Allah diridir ve ölmez” diyerek Âl-i İmrân 144. ayetini okudu. Ardından halife seçildi. Hilâfeti iki yıl üç ay kadar sürdü. Bu kısa sürede zekât vermeyi reddedenler ve sahte peygamberlik iddiasında bulunanlarla mücadele ederek devletin birliğini korudu; Kur’an’ın ayetlerinin bir mushafta toplanmasını sağladı; Şam ve Irak yönünde fetihlerin kapısını açtı.",
              "Hz. Ebû Bekir sade ve duygusal bir insandı; Kur’an okurken gözyaşlarına hâkim olamadığı için namazda okumasının dinleyenleri etkilediği rivayet edilir. Peygamberimiz hastalığında, kendi yerine namaz kıldırmasını emretti; bu durum, sahâbîlerin ona verdiği değerin ve hilâfete gelişinin en güçlü işaretlerinden biri sayılır. Hilâfeti sırasında kendisi için geçim ücreti alırken bile ölmeden önce hesabını görüp fazlasını beytülmâle iade etmek istediği anlatılır. Hz. Ebû Bekir, hicrî 13. yılda (634) Medine’de 63 yaşında vefat etti ve Peygamberimizin yanına defnedildi. Zenginken sade yaşadı, yüksek makamdayken mütevazı kaldı. Arkasında mal değil, güçlü bir iman, sadakat ve adalet örneği bıraktı.",
          ],
          "ders": "Gerçek dostluk ve sadakat, hem imanda hem fedakârlıkta tereddütsüz davranmakla ortaya çıkar."},
         {"baslik": "Hz. Ömer b. Hattâb", "tarih": "Vefat: 23/644 (Zilhicce’de yaralandı, Muharrem 24’te vefat etti); “el-Fârûk”; Aşere-i Mübeşşere’den; ikinci halife",
          "metin": [
              "Hz. Ömer (r.a.), Mekke’de Kureyş’in Adî koluna mensuptu. Güçlü yapılı, cesur, ağırbaşlı ve adalete düşkün biriydi. Okuma yazma bilen az sayıdaki Mekkelilerden biri olarak da anılır. İslâm’ın ilk yıllarında müşriklerin saflarında yer aldı ve Müslümanlara karşı sert davrandı.",
              "Peygamberimizin “Allah’ım! İslâm’ı Ömer b. Hattâb veya Ebû Cehil ile destekle” diye dua ettiği rivayet edilir (Tirmizî). Hz. Ömer’in Müslüman oluşu, peygamberliğin altıncı yılı civarına denk gelir. Bilinen rivayete göre kız kardeşinin evinde Tâhâ sûresinin ilk ayetlerini dinleyince kalbi yumuşadı ve Peygamberimizin huzuruna giderek iman etti. İslâm’a girişinden sonra Müslümanlar Kâbe’de açıkça ibadet edebilmeye başladılar; bu yüzden ona “hakla bâtılı ayıran” anlamında “Fârûk” denildi.",
              "Hicret’te Medine’ye giden Müslümanlar arasında yer aldı ve Bedir’den itibaren bütün büyük savaşlarda Peygamberimizin yanında bulundu. Kızı Hz. Hafsa, Peygamberimizle evlenerek “Mü’minlerin annesi” oldu. Peygamberimiz onun hakkında şöyle buyurmuştur: “Şeytan, senin gittiğin yoldan gitmez” (Buhârî, Müslim). Bazı konularda onun görüşüne uygun ayetlerin indiği de rivayet edilir.",
              "Hz. Ebû Bekir’in vefatıyla halife oldu ve yaklaşık on yıl altı ay görev yaptı. Bu dönemde İslâm devleti Suriye, Filistin, Irak, İran ve Mısır’a kadar genişledi. Kudüs 15/636’da, kuşatma altındaki şehir halkıyla yapılan bir anlaşma sonucu teslim alındı; halk can, mal ve ibadet yerleri bakımından güvenceye kavuştu. Hicrî takvimin başlangıcının Hicret olarak belirlenmesi de onun zamanında (17/638) gerçekleşmiştir.",
              "Hz. Ömer’in hilâfeti, adalet ve halkın durumunu bizzat denetleme anlayışıyla tanınır. Gece Medine sokaklarında dolaşıp ihtiyaç sahiplerini araştırdığı, valilerini sorumlu tuttuğu ve kendisine karşı yapılan eleştirileri dinlediği çeşitli kaynaklarda anlatılır. Devlet teşkilâtında divan kayıtlarını düzenledi, yetim ve yoksullara maaş bağladı. Yüksek makamında dahi yamalı elbise giyecek kadar sade yaşadığı bilinir.",
              "Hicrî 23. yılın Zilhicce ayında sabah namazı sırasında Mecûsî bir köle olan Ebû Lü’lüe tarafından hançerlendi. Birkaç gün sonra yaklaşık 63 yaşında vefat etti ve Hz. Ebû Bekir’in yanında, Peygamberimizin yanına defnedildi. Hayatı boyunca adaleti her şeyin üzerinde tuttu ve Allah’tan korkarak sorumluluk taşıdı.",
              "Peygamberimizin vefatından sonra Hz. Ebû Bekir’in halifeliği konusunda ilk adım atanlardan biri de Hz. Ömer’dir. Hz. Ebû Bekir ölüm döşeğinde, sahâbîlerle istişare ettikten sonra onun halifeliğini önerdi. Hz. Ömer, “Emîrü’l-müminîn” unvanını kullanan ilk halifedir. Kur’an’ı mushaf hâline getirme fikrini Hz. Ebû Bekir’e ilk ileten de odur; Yemâme’de pek çok hafızın şehit olması üzerine duyduğu endişe bu çalışmanın başlangıcı olmuştur.",
          ],
          "ders": "Gücün asıl değeri, onu adaleti ayakta tutmak ve halkın hakkını korumak için kullanmaktadır."},
         {"baslik": "Hz. Osman b. Affân", "tarih": "Vefat: 35/656 (şehit); “Zinnûreyn”; Aşere-i Mübeşşere’den; üçüncü halife",
          "metin": [
              "Hz. Osman (r.a.), Mekke’de Kureyş’in Emevî koluna mensup, zengin ve nezaket sahibi bir tüccardı. Hayâsıyla ünlüydü. Peygamberimiz onun hakkında “Meleklerin bile hayâ ettiği bir kimseden ben hayâ etmeyeyim mi?” buyurmuştur (Müslim).",
              "Hz. Ebû Bekir’in tebliği üzerine İslâm’a ilk girenler arasında yer aldı. Bu yüzden ailesinin sert tepkisiyle karşılaştı. Müşriklerin baskısı artınca Müslümanların Habeşistan’a yaptığı ilk hicrete eşi Hz. Rukiyye ile birlikte katıldı; sonra Medine’ye de hicret etti. İki hicret yaptığı için hicret sahibi olarak anılır.",
              "Peygamberimizin önce Rukiyye’yi, onun vefatından sonra Ümmü Gülsüm’ü ona nikâhlaması sebebiyle “iki nur sahibi” anlamında “Zinnûreyn” lakabını aldı. Bedir Savaşı sırasında eşi Hz. Rukiyye ağır hasta olduğundan Peygamberimizin emriyle Medine’de kaldı; Peygamberimiz ona Bedir ganimetinden pay ve sevap müjdeledi.",
              "Cömertliğiyle ünlüydü. Medine’de içme suyu sıkıntısı olduğunda, Yahudi bir adamın elindeki Rûme kuyusunu satın alarak Müslümanlara vakfetti. Tebük Seferi’nde orduyu hazırlamak için çok sayıda deve, hayvan ve mal bağışladı; Peygamberimiz bu davranışı için “Bundan sonra Osman ne yaparsa yapsın, ona zarar vermez” buyurmuştur (Tirmizî). Hudeybiye’de Mekkelilerle görüşmek için elçi gönderildiği sırada öldürüldüğü haberi yayılınca Müslümanlar Bîat-ı Rıdvan’a katıldılar. Peygamberimiz kendi elini Osman’ın eli sayarak onun adına biat etti.",
              "Hz. Ömer’in vefatından sonra şûra ile halife seçildi ve yaklaşık on iki yıl görev yaptı. Onun döneminde fetihler sürdü, Kıbrıs’a deniz seferi yapıldı. Müslümanlar arasında Kur’an’ın okunuşunda ihtilâf çıkma ihtimaline karşı, Hz. Ebû Bekir zamanında toplanmış sahifeleri esas alarak çoğaltılan mushafların başlıca şehirlere gönderilmesi onun en önemli hizmetlerindendir.",
              "Hilâfetinin son yıllarında yönetim eleştirileri arttı ve isyancılar Medine’ye geldi. Güçlü bir direniş yerine kan dökülmesini önlemeyi seçti; evi kuşatıldı. Hicrî 35. yılın Zilhicce ayında, Kur’an okurken şehit edildi. Yaşı konusunda farklı rivayetler vardır; seksen yaş civarında olduğu belirtilir. Baki Mezarlığı’nın yanındaki Hışş-ı Kevkeb’e defnedildi.",
              "Hz. Osman’ın hilâfetinde Müslümanlar bolluk içindeydi; ancak yakınlarına verdiği görevler bazı çevrelerde eleştirildi. O ise sabır ve yumuşak davranmayı seçti. Kuşatma sırasında yardım etmek isteyen sahâbîlere kendisi uğruna kan dökülmesini istemediğini söylediği anlatılır. Peygamberimizin ona fitne günlerinde sabrı tavsiye ettiğine dair rivayetler vardır; Osman bu sebeple sonuna kadar direnişe başvurmadı. Hayâ, cömertlik ve sabır; Hz. Osman’ın hatırasında birleşen üç temel erdemdir.",
          ],
          "ders": "Malını ve makamını ümmetin hayrına harcayan, fitne karşısında kan dökmeyi göze almayan kişi gerçek bir örnektir."},
         {"baslik": "Hz. Ali b. Ebî Tâlib", "tarih": "Vefat: 40/661 (şehit); “Ebû Türâb”, “Esedullah”; Aşere-i Mübeşşere’den; dördüncü halife",
          "metin": [
              "Hz. Ali (r.a.), Peygamberimizin amcası Ebû Tâlib’in oğludur. Küçük yaşta, Mekke’de kıtlık görülen bir dönemde Peygamberimizin himayesine girdi ve onun evinde büyüdü. Çocuklar arasında ilk Müslüman olan kişidir; bu sırada on yaş civarında olduğu rivayet edilir. Peygamberimiz onun terbiyesiyle bizzat ilgilenmiştir.",
              "Hicret gecesi Peygamberimizin yatağında yatarak büyük bir riski göze aldı. Peygamberimiz Mekke’den ayrılmıştı; Ali ise ona emanet edilen eşyaları sahiplerine teslim ettikten sonra Medine’ye hicret etti. Bu olay, onun cesaretini ve güvenilirliğini gösterir. Medine’de Peygamberimizin kızı Hz. Fâtıma ile evlendi; Hasan ve Hüseyin onların çocuklarıdır.",
              "Bedir’den Hendek’e kadar bütün büyük savaşlarda ön saflarda çarpıştı. Hayber’de Peygamberimiz “Bayrağı yarın, Allah ve Resûlünü seven, Allah ve Resûlünün de sevdiği bir kişiye vereceğim” buyurdu; ertesi gün bayrağı Ali’ye verdi ve kale fethedildi (Buhârî, Müslim). Tebük Seferi’ne çıkarken Medine’de bırakıldığında üzülünce Peygamberimiz ona “Musa’ya göre Harun ne ise, sen de bana göre öylesin” buyurdu (Buhârî, Müslim). Yine, “Ben kimin dostu isem Ali de onun dostudur” hadisi Tirmizî’de rivayet edilir.",
              "İlim ve hikmetle de tanınırdı. Hilâfet öncesinde Hz. Ebû Bekir, Hz. Ömer ve Hz. Osman döneminde de danışılan âlimlerden biri oldu. Şiirleri ve veciz sözleri sonraki dönemlerde derlenmiş; ona nisbet edilen bazı eserlerin sıhhati tartışmalı olsa da onun hitabet gücü kaynaklarda anlatılır. Zâhidâne yaşamasıyla bilinir.",
              "Hz. Osman’ın şehit edilmesinden sonra halife seçildi. Hilâfet dönemi iç karışıklıklar içinde geçti; Cemel (36/656) ve Sıffîn (37/657) savaşları yaşandı. Bu olaylar Müslümanlar arasında derin yaralar açtı. Hz. Ali, ihtilâflara rağmen âdil davranmaya ve ümmetin birliğini korumaya çalıştı.",
              "Hz. Ali, Hendek Savaşı’nda hendeği aşan müşrik savaşçı Amr b. Abdüved ile teke tek çarpışmış ve onu yenmiştir. Bununla birlikte kuvveti kadar yumuşak huyluluğuyla da tanınırdı. Peygamberimiz ona “Ebû Türâb” (toprağın babası) adını vermiştir; Medine’de Mescid’de toprağa uzandığı bir sırada Peygamberimizin bu sözü söylediği rivayet edilir (Buhârî, Müslim).",
              "Kûfe’de yaşadığı dönemde, hicrî 40. yılın Ramazan ayında sabah namazına giderken Haricî İbn Mülcem tarafından kılıçla yaralandı ve birkaç gün sonra vefat etti. Yaşının 63 olduğu rivayet edilir. Kabri hakkında farklı görüşler vardır. Arkasında ilim, cesaret ve sadelik örneği bıraktı.",
          ],
          "ders": "Cesaret ve ilim birleştiğinde, hak yolda sebat ve sadelik en güçlü miras olur."},
         {"baslik": "Hz. Talha b. Ubeydullah", "tarih": "Vefat: 36/656 (Cemel); “Talhatü’l-Hayr”, “Talhatü’l-Cûd”; Aşere-i Mübeşşere’den",
          "metin": [
              "Hz. Talha (r.a.), Mekke’de Kureyş’in Teym koluna mensuptu; Hz. Ebû Bekir’le aynı kabileden olup ticaretle uğraşan zengin bir kişiydi. Genç yaşta Şam taraflarına yaptığı bir ticaret seferinde, Busra’da bir râhibin Peygamberimiz hakkında konuştuğunu duydu. Mekke’ye döndüğünde Hz. Ebû Bekir’in daveti üzerine Peygamberimizin yanına giderek iman etti.",
              "İslâm’a girişinin ardından ailesinin tepkisiyle karşılaştı. Rivayete göre annesi ve kabilesi tarafından sıkıntıya sokuldu. Bütün bunlara rağmen imanından vazgeçmedi.",
              "Bedir Savaşı sırasında Peygamberimizin görevlendirmesiyle bir keşif için Medine dışında bulunduğundan savaşa katılamadı. Peygamberimiz ona yine de ganimetten pay ve ecir müjdeledi. Bundan sonra bütün savaşlara katıldı.",
              "Asıl şöhretini Uhud’da kazandı. Müslüman saflar dağılıp Peygamberimiz müşriklerce hedef alındığında Talha, onun yanından ayrılmadı; okları ve kılıç darbelerini bedeniyle karşıladı. Buhârî’deki rivayete göre elindeki yaralanma yüzünden eli felç olmuştu. Hz. Ebû Bekir, Uhud’dan söz ederken “O gün bütünüyle Talha’nın günüydü” derdi. Peygamberimiz onun için “Talha’ya Cennet vacip oldu” buyurmuştur (Tirmizî). Ayrıca Tirmizî’de, yeryüzünde yürüyen bir şehide bakmak isteyen kişinin Talha’ya bakması gerektiği rivayet edilir.",
              "Zenginliği ölçüsünde cömertti. Peygamberimiz ona Uhud’daki gayretinden dolayı “Hayr” lakabını, cömertliği sebebiyle de “Cûd” lakabını verdi. Fakirlerin ve akrabalarının ihtiyaçlarını gizlice karşılardı. Elindeki malı çoğu zaman ihtiyaç sahiplerine dağıtmadan evine götürmezdi, diye anlatılır.",
              "Hz. Osman’ın şehadeti sonrasında çıkan karışıklıklarda Basra tarafına gitti. Hz. Ali ile Cemel Savaşı’nda karşı karşıya geldi. Savaş sırasında yaşadığı pişmanlıkla ilgili anlatılar vardır; savaş meydanında isabet eden bir okla şehit düştü. Yaş olarak altmışlı yıllarında olduğu belirtilir. Basra’ya defnedildi. Peygamberimizin vefatına kadar onun yanından ayrılmayan bu sahâbî, hayatını Uhud’daki o fedakârlığın şerefiyle sürdürdü ve Allah’a karşı mahcubiyet duyarak, yaptıklarını hiçbir zaman büyütmedi.",
              "Hz. Talha’nın hâli, onun öğrenmeye ve ibadete olan düşkünlüğüyle de ilgilidir. Peygamberimizin sohbetlerinde bulunmaya özen gösterir, hadis rivayetinde ihtiyatlı davranırdı. Ticaretteki başarısı kendisini dünyaya bağlamamış; Müslümanlara yardım için yeri geldiğinde en yakınlarına bile mal gönderirdi. Hz. Ömer’in hilâfet şûrasında adı geçen kişilerden biridir; ancak o sırada Medine’de olmadığından görüşü bu toplantıda bulunamamıştır. Hayatı, Peygamberimizi korumak için kendini feda eden bir müminin sadakatini yansıtır.",
          ],
          "ders": "Sevdiğin uğruna verilen fedakârlık, bedeniyle ve malıyla birlikte olursa değer kazanır."},
         {"baslik": "Hz. Zübeyr b. Avvâm", "tarih": "Vefat: 36/656 (Cemel); “Havârî-yi Resûlullah”; Aşere-i Mübeşşere’den",
          "metin": [
              "Hz. Zübeyr (r.a.), Peygamberimizin halası Safiyye’nin oğludur; ayrıca Hz. Hatice’nin kardeşinin çocuğudur. Mekke’de Esed kabilesine mensuptu. Annesi onu sert terbiye ederek yiğit bir genç olarak yetiştirdi. İslâm’a çok genç yaşta, on beş-on altı yaşlarında girdiği rivayet edilir.",
              "İmanı sebebiyle amcası tarafından işkence gördüğü anlatılır; bununla birlikte inancından dönmedi. Habeşistan’a hicret edenler arasında yer aldı, sonra Medine’ye gitti. Ebû Bekir’in kızı Hz. Esmâ ile evlendi; oğulları Abdullah b. Zübeyr Medine doğumlu ilk Müslüman çocuk olarak anılır.",
              "Bedir’de başına sarık bağlamıştı; rivayete göre melekler de o gün benzer şekilde indi. Uhud, Hendek, Hayber ve Mekke’nin fethinde de Peygamberimizin yanında idi. Hendek Savaşı’nda Beni Kurayza’nın durumunu araştırmak için gönüllü olduğunda Peygamberimiz, “Her peygamberin bir havârisi vardır; benim havârim Zübeyr’dir” buyurdu (Buhârî, Müslim).",
              "Cesareti savaş meydanlarında belli olurdu. Müslümanlar arasında Allah yolunda ilk kılıç çeken kişi olduğu rivayet edilir. Yermük Savaşı’nda ve Mısır’ın fethinde önemli görevler üstlendi; Mısır’ın fethinde kuşatılmış kale surlarına tırmanması anlatılır.",
              "Zenginliği olmasına rağmen sade yaşadı. Ticaretle kazandığı malı Allah yolunda harcardı. Ölümü sırasında borçlu olduğu, oğlu Abdullah’ın bu borcu ödediği rivayet edilir. Hz. Ömer’in şûrasında altı kişiden biri olarak adı geçer.",
              "Hz. Osman’ın şehadetinden sonraki ihtilâflarda Hz. Talha ile birlikte Basra yönüne gitti. Cemel Savaşı’nda Rivayete göre Hz. Ali ona Peygamberimizin söylediği bir sözü hatırlattı; bunun üzerine Zübeyr savaşmaktan vazgeçip meydandan ayrıldı. Dönüş yolunda Vâdi’s-Sibâ’da Amr b. Cürmûz tarafından öldürüldü. Hz. Ali, kılıcı getirenlere üzülerek karşılık vermiştir. Yaşı altmışlı yıllarda olduğu belirtilir. Peygamberimizin ona duyduğu güven, yalnızca akrabalıktan değil, gösterdiği sadakat ve bağlılıktan kaynaklanıyordu; bu yüzden onu keşif ve haber getirme gibi zor görevlere gönderirdi.",
              "Hz. Zübeyr ticaret ve çiftçilikle uğraştı; Medine’de ve Mısır tarafında arazileri vardı. Sade yaşar, giyimine özen göstermezdi. Oğlu Abdullah, babasının Allah yolunda gösterdiği gayreti ve borcu üstlenişini daima saygıyla anlatır. Savaşta aldığı yara izleriyle de tanınır; Peygamberimiz ona ve diğer sahâbîlere çeşitli görevler verdiğinde hiç tereddüt etmeden yerine getirirdi. Hayatı; cesaret, sadakat ve Allah yolunda her fedakârlığa hazır olmanın örneğidir.",
          ],
          "ders": "Gerçek cesaret, hakkı savunmak kadar yanıldığını anladığında geri adım atabilmektir."},
         {"baslik": "Hz. Abdurrahman b. Avf", "tarih": "Vefat: 32/652 (Medine); Aşere-i Mübeşşere’den; Şûra üyesi",
          "metin": [
              "Hz. Abdurrahman b. Avf (r.a.), Mekke’de Kureyş’in Zühre koluna mensuptu. Cahiliye devrindeki adı Abdü Amr veya Abdülkâbe’ydi; Peygamberimiz ona Abdurrahman adını verdi. Hz. Ebû Bekir’in tebliğiyle İslâm’a ilk girenler arasında yer aldı. Hem Habeşistan’a hem de Medine’ye hicret etti.",
              "Medine’de Peygamberimiz, muhacirlerle ensâr arasında kardeşlik tesis etti. Abdurrahman’ın kardeşi Sa’d b. Rebî oldu. Sa’d, malının yarısını ve iki eşinden birini ona teklif etti. Abdurrahman, “Allah, ailene ve malına bereket versin; bana çarşıyı göster” diyerek bu teklifi kabul etmedi (Buhârî). Kısa sürede ticarete başlayıp kazanç sağladı.",
              "Bedir’de bulundu ve Uhud’da Peygamberimizin yanında sebat gösterenlerden oldu. Uhud’da yirmiden fazla yara aldığı ve ön dişlerinin kırıldığı rivayet edilir. Tebük Seferi sırasında Peygamberimiz bir namazda onun arkasında namaz kıldı; bu olay, büyük bir şerefle anılır. Peygamberimiz onu Dûmetü’l-Cendel’e gönderirken kendi elleriyle sarığını bağladı.",
              "Zenginliğini cömertlikle kullandı. Tebük’te büyük bağışlarda bulundu; Uhud ve Bedir’de savaşanlar için vasiyetle mal bıraktı. Peygamberimizin hanımlarına bahçe bağışladığı rivayet edilir. Medine’ye gelen büyük ticaret kervanlarının yükünü ihtiyaç sahiplerine dağıttığı, kaynaklarda anlatılır; ayrıntılar rivayetlere göre değişir.",
              "Hz. Ömer’in vefatı öncesinde belirlenen altı kişilik şûranın üyesiydi ve halife seçiminde hakem rolü üstlendi. Hz. Osman’ın seçilmesinde belirleyici oldu. Kendisi halifelikten uzak durdu. Hz. Ömer’in hilâfeti döneminde hacca çıkan eşlerle birlikte seyahat edip onlara hizmet etti.",
              "Hicrî 32. yılda (652) Medine’de yaklaşık yetmiş iki yaşında vefat etti. Cenaze namazını Hz. Osman kıldırdı, Baki Mezarlığı’na defnedildi. Zenginliğine rağmen tevazu sahibiydi. Bir gün yemek önüne getirildiğinde Mus’ab b. Umeyr ve Hamza gibi şehitleri hatırlayıp ağladığı rivayet edilir.",
              "Hz. Abdurrahman, ticaret ahlâkının güzel bir örneğidir. Helâl kazanca önem verir, ticarette yalan ve hileden kaçınırdı. Peygamberimiz onun için bereket duası etmiş, bu yüzden elini her attığı işte kazanç getirdiğini söylemiştir, diye anlatılır. Hz. Ömer’in hacca giderken Müminlerin annelerine eşlik etmesi için onu görevlendirmesi, güvenilirliğinin de göstergesidir. Çok zengin olmasına rağmen ahirette hesap korkusunu hiç unutmadı. Hayatı, helâl kazancın ve cömertliğin Allah yolunda nasıl bir güce dönüşebileceğini gösterir.",
          ],
          "ders": "Mal, kalpte değil elde tutulduğunda; hem rızkı hem huzuru artırır."},
         {"baslik": "Hz. Sa'd b. Ebî Vakkâs", "tarih": "Vefat: 55/675 (yaklaşık); Aşere-i Mübeşşere’den; Kâdisiye komutanı; “Müstecâbü’d-da‘ve”",
          "metin": [
              "Hz. Sa’d (r.a.), Mekke’de Kureyş’in Zühre koluna mensuptu; annesi Hamne ile Peygamberimizin annesi Âmine aynı kabiledendi. Bu yüzden Peygamberimiz onun için “Bu benim dayımdır; kim benim gibi bir dayı gösterebilir?” demiştir (Tirmizî). Henüz on yedi yaşındayken İslâm’a girdi; erkekler arasında ilk Müslümanlardan biri olarak anılır.",
              "İslâm’a girmesine annesi sert karşı çıktı; Müslüman olmaktan vazgeçmezse yemeyip içmeyeceğini söyledi. Rivayete göre Hz. Sa’d, “Anneciğim, yüz canın olsa ve birer birer çıksa yine dinimi bırakmam” diye cevap verdi. Bu olay üzerine Lokman 15. ayetin indiği rivayet edilir: ana babaya iyilik emredilir ama Allah’a ortak koşmaları istenirse itaat edilmez.",
              "Allah yolunda ilk ok atan kişinin Sa’d olduğu rivayet edilir (Buhârî). Uhud’da Peygamberimiz ona “At, anam babam sana feda olsun” diye seslenmiştir (Buhârî, Müslim). Ayrıca Peygamberimizin onun için “Allah’ım, onun duasını kabul et, atışını isabetli kıl” diye dua ettiği anlatılır; bu yüzden duası makbul olan anlamına “Müstecâbü’d-da‘ve” diye anılırdı. Bedir’den itibaren bütün savaşlara katıldı.",
              "Hz. Ömer zamanında Sasânî devletine karşı yapılan Kâdisiye Savaşı’nda (15/636 civarı) İslâm ordusunun komutanıydı. Zafer, İran’ın fethinin yolunu açtı; ardından Medâin ele geçirildi. Daha sonra Kûfe şehrinin kuruluşunda görev aldı ve bir süre valilik yaptı. Hz. Ömer’in şûra üyelerinden biri olarak da anılır.",
              "Hz. Osman’ın hilâfeti döneminde de çeşitli görevlerde bulundu. Hz. Osman’ın şehadeti sonrasındaki fitne döneminde taraf olmadı; kenara çekilerek Medine yakınlarındaki Akîk’te yaşadı. Savaşlardan uzak durmayı tercih etti. Rivayete göre kimin haklı olduğunu açıkça gösterecek bir ölçü görmedikçe kılıç çekmeyeceğini söylemiştir.",
              "Hz. Sa’d, Veda Haccı sırasında Mekke’de ağır bir hastalığa yakalandığında Peygamberimiz onu ziyaret etti. Sa’d, malının tamamını ya da yarısını vasiyet etmek istedi; Peygamberimiz “Üçte biri, üçte bir de çoktur. Varislerini zengin bırakman onları insanlara el açar hâlde bırakmandan hayırlıdır” buyurdu (Buhârî, Müslim). Bu hadis, vasiyet hükümlerinin temelini oluşturan rivayetlerdendir. Hz. Sa’d, bu hastalıktan iyileşti ve uzun yıllar yaşadı.",
              "Hicrî 55. yıl civarında (675) Akîk’te vefat etti. Cenazesi Medine’ye getirilip Baki Mezarlığı’na defnedildi. Aşere-i Mübeşşere’nin en son vefat eden üyesi olarak bilinir. Geride güçlü bir sabır, kararlılık ve ana babaya saygı örneği bıraktı. Peygamberimizin akrabası olmasına rağmen üstünlüğünü nesebinde değil, imanında ve hizmetinde aradı.",
          ],
          "ders": "Allah’a bağlılık, en yakın bağların bile önünde gelir; ama anne babaya saygı yine de bırakılmaz."},
         {"baslik": "Hz. Saîd b. Zeyd", "tarih": "Vefat: 51/671 (yaklaşık); Cennetle müjdelenen on sahâbeden biri",
          "metin": [
              "Saîd b. Zeyd, Kureyş'in Adî koluna mensuptur ve Hz. Ömer'in amcasının oğludur. Babası Zeyd b. Amr b. Nüfeyl, Cahiliye döneminde putlara tapmayı ve putlara kesilen hayvanın etini yemeyi reddeden, Hz. İbrâhim'in dinini arayan bir kişiydi. Hz. Saîd böyle bir evde yetişti; doğruyu arama azmini ve putlara karşı içten gelen mesafeyi babasından aldı.",
              "Hz. Saîd, İslâm'ın ilk yıllarında Müslüman oldu. Eşi Fâtıma, Hz. Ömer'in kız kardeşiydi. Rivayete göre Hz. Ömer, kız kardeşinin evinde Kur'an okunduğunu duydu ve bu karşılaşma onun İslâm'a yönelmesine vesile oldu. Hz. Saîd ve eşi, Mekke'deki baskıya rağmen inançlarında sebat ettiler.",
              "Hicretten sonra Medine'de Peygamberimizin (s.a.v.) yanında yer aldı. Bedir sırasında Peygamberimiz onu ve Talha b. Ubeydullah'ı Kureyş kervanının durumunu araştırmak üzere görevlendirmişti. Onlar dönmeden savaş yapıldığı için fiilen katılamadılar; ancak Peygamberimiz onlara da ganimetten pay verdi ve onları Bedir'e katılanlar arasında saydı. Daha sonra Uhud, Hendek ve sonraki savaşlarda Peygamberimizle birlikte bulundu.",
              "Hz. Saîd'in adı, Peygamberimizin cennetle müjdelediği on sahâbî arasında anılır. Ebû Dâvûd ve Tirmizî'de geçen hadiste Peygamberimiz Ebû Bekir, Ömer, Osman, Ali, Talha, Zübeyr, Abdurrahman b. Avf, Sa'd b. Ebî Vakkâs, Ebû Ubeyde ve Saîd b. Zeyd'in cennetlik olduğunu bildirmiştir. Hz. Ebû Bekir ve Hz. Ömer dönemlerindeki Şam fetihlerine de katıldığı bilinir.",
              "Onun hayatında haksızlıktan sakınma hassasiyeti öne çıkar. Medine'de Ervâ bint Üveys adlı bir kadın, Hz. Saîd'in kendi toprağından bir kısmını aldığını ileri sürüp yönetime şikâyette bulundu. Hz. Saîd şu hadisi hatırlattı: \"Kim bir karış yeri haksızlıkla alırsa, kıyamet günü o yer yedi kat yere kadar boynuna dolanır.\" (Buhârî, Müslim) Bu hadis, başkasının hakkına el uzatmanın âhiretteki ağır sonucunu bildirir ve onun bu konudaki titizliğini yansıtır.",
              "Hz. Saîd, Hz. Muâviye döneminde, 51/671 yılı civarında, yetmiş yaşını aşmış hâlde Medine yakınlarındaki Akîk'te vefat etti. Cenazesi Medine'ye getirilip defnedildi. Arkasında, Kur'an'ın gösterdiği hakikati erken yaşta kabul eden, mal ve makam hırsına kapılmayan, hakkı gözeten bir sahâbî örneği bıraktı.",
              "Hz. Saîd, babasının Cahiliye'deki durumunu da unutmadı. Zeyd b. Amr, vefatından önce Peygamberimizle karşılaşmamıştı; Saîd, Peygamberimize babası için Allah'tan af dileyip dileyemeyeceğini sordu. Peygamberimizin, onun kıyamet günü tek başına bir ümmet olarak diriltileceğini buyurduğu rivayet edilir. Bu, hakkı samimiyetle arayanın değerinin Allah katında kaybolmadığını gösterir. Hz. Saîd, sade bir hayat sürdü, ticaretle uğraştı ve Medine'de sevildi.",
          ],
          "ders": "Hakkı arayan ve başkasının hakkından sakınan kişi, Allah katında da insanlar arasında da şerefli bir yer kazanır."},
         {"baslik": "Hz. Ebû Ubeyde b. Cerrâh", "tarih": "Vefat: 18/639; 'Eminü'l-Ümme' (bu ümmetin emini)",
          "metin": [
              "Âmir b. Abdillah b. Cerrâh, Kureyş'in Fihr koluna mensuptur ve Ebû Ubeyde künyesiyle tanınır. Hz. Ebû Bekir'in daveti üzerine İslâm'a girenlerin ilkleri arasındadır. Mekke'de müşriklerin eziyetine sabretti; kaynaklara göre Habeşistan'a hicret edenler arasında da yer aldı, sonra Medine'ye göç etti.",
              "Peygamberimiz (s.a.v.) onun güvenilirliğini şu sözle taçlandırdı: \"Her ümmetin bir emini vardır; bu ümmetin emini de Ebû Ubeyde b. Cerrâh'tır.\" (Buhârî, Müslim) Necran heyeti, aralarında hüküm verecek güvenilir birini istediğinde Peygamberimiz bu işi ona verdi. Bu söz, ona \"Eminü'l-Ümme\" lakabını kazandırdı.",
              "Bedir, Uhud, Hendek dahil bütün büyük savaşlara katıldı. Rivayete göre Bedir'de müşrik saflarında bulunan babasıyla karşı karşıya geldi; kendisine yaklaşan babasını öldürmek zorunda kaldı. Uhud'da Peygamberimizin miğferinin halkaları yanağına batınca, o halkaları dişleriyle çekip çıkarmış, bu sırada ön dişlerinden ikisi kırılmıştır. Buhârî'de, Peygamberimizin kendisini komutan tayin ettiği Seyfülbahr seferinin anlatıldığı rivayet de yer alır: üç yüz kişilik birlik azığı tükenince sahilde dev bir balık bulup günlerce ondan beslenmiştir.",
              "Peygamberimiz'in vefatından sonra Sakîfe'de Hz. Ebû Bekir, Müslümanların başına geçmesi için Hz. Ömer ve Hz. Ebû Ubeyde'nin ellerini göstermiş; ikisi de bu teklifi kabul etmeyip Hz. Ebû Bekir'e biat etmiştir. Hz. Ebû Ubeyde, Hz. Ebû Bekir'in halifeliğinde Hazine işleriyle de ilgilendi ve Şam fetihlerine komutan olarak gönderildi.",
              "Hz. Ömer döneminde Şam cephesinin başkomutanlığını üstlendi. Yermük Savaşı'nda ve Dımaşk, Humus, Halep, Kudüs gibi şehirlerin fethinde Müslüman orduya önderlik etti. Fethedilen yerlerde halka adil ve yumuşak davranılmasına özen gösterdi; sivil halkın can ve mal güvenliğine saygı gösterdi.",
              "Hicri 18 (639) yılında Şam'da Amvâs vebası çıkınca Hz. Ömer, onu Medine'ye çağırmak istedi. Hz. Ebû Ubeyde ordusunun yanında kalmayı tercih etti. Aynı salgında, yaklaşık elli sekiz yaşında vefat etti; Ürdün'deki Amvâs yakınlarında defnedildi. Yoksul yaşadı, sade giyindi; makamı yüzünden değişmedi. Arkasında, güvenilirliği ve alçakgönüllülüğüyle anılan örnek bir kumandan ve emin bir kul hatırası bıraktı.",
              "Hz. Ebû Ubeyde'nin tevazuu, Hz. Ömer'in Şam'a gelişinde de görülür. Hz. Ömer, ondan evini görmek istediğinde, içeride kılıcı, kalkanı ve devesinin semerinden başka bir şey olmadığını gördü. Ordu komutanı hâlâ bir asker sadeliğiyle yaşıyordu. Fethedilen şehirlerde ona verilen mallara kendi için hiçbir şey ayırmazdı; bu, Hz. Ömer'in onun hakkında övgü dolu sözler söylemesine vesile olmuştur.",
          ],
          "ders": "Güven, bir insana verilebilecek en büyük unvandır; makam ve güç, ona sahip olan alçakgönüllü olduğunda ümmete hayır getirir."},
         {"baslik": "Hz. Bilâl-i Habeşî", "tarih": "Vefat: yaklaşık 20/641 (Dımaşk); Peygamberimizin müezzini",
          "metin": [
              "Bilâl, Habeşli bir anneden doğmuş, Mekke'de Cumah oğullarından Ümeyye b. Halef'in kölesi olarak yaşamıştı. İslâm'ın ilk Müslümanlarından biri olarak Mekke'de inancını gizlemeyip ilan etti. Bu yüzden köle sahibinin ağır işkencesine uğradı.",
              "Rivayetlere göre Ümeyye, onu kızgın kumlara yatırır, göğsüne ağır bir kaya koyar ve Allah'ı inkâr etmesini isterdi. Bilâl ise yalnızca \"Ehad, Ehad\" (Allah bir, Allah bir) diyerek cevap verirdi. Hz. Ebû Bekir onu bu zulümden kurtarmak için satın alıp azat etti. Böylece köle olan Bilâl, hür Müslümanlar arasında yerini aldı.",
              "Hicretten sonra Medine'de ezan usulü belirlenirken, Abdullah b. Zeyd'in gördüğü rüya Peygamberimiz tarafından uygun görüldü ve ezanı okuma görevi, sesi gür ve güzel olduğu için Bilâl'e verildi. Böylece İslâm'ın ilk müezzini oldu. Onun sesi Mescid-i Nebevî'den Medine'ye yayıldı.",
              "Bedir Savaşı'nda eski işkencecisi Ümeyye b. Halef de müşrik safındaydı ve savaşta öldürüldü. Hz. Bilâl, Peygamberimizin yanında savaşa katıldı, sonraki gazvelerde de bulundu. Mekke'nin fethi günü, Peygamberimizin emriyle Kâbe'nin üstüne çıkıp ezan okudu. Bir zamanlar Mekke sokaklarında işkence gören köle, şimdi aynı şehrin en kutsal yerinde Allah'ın adını yüceltiyordu.",
              "Peygamberimiz ona şöyle buyurmuştur: \"Ey Bilâl! İslâm'da yaptığın en ümit verici amelin nedir? Çünkü cennette önümde ayak seslerini duydum.\" Bilâl, gece gündüz abdest aldığında namaz kılmaya çalıştığını söyledi. (Buhârî, Müslim) Kur'an'daki \"Allah katında en değerli olanınız, en çok takvâ sahibi olanınızdır\" (Hucurât, 13) âyetinin canlı bir örneği sayılır.",
              "Peygamberimizin vefatından sonra Medine'de ezan okumak ona ağır geldi; rivayete göre Şam'a giderek cihad yolunda kaldı. Hicri 20 (641) yılı civarında Dımaşk'ta, altmış yaşlarında vefat etti; vefat tarihi ve yeri hakkında farklı rivayetler vardır. Ardında, soyun ve rengin değil takvanın değer ölçüsü olduğunu hayatıyla gösteren bir hatıra bıraktı.",
              "Bilâl'in Müslümanlar arasındaki yeri sadece müezzinlikle sınırlı değildi. Peygamberimizin evinde ve seferlerinde yanında bulunur, yardım isteyenlerin ihtiyaçlarını Peygamberimize iletir, gelen malları dağıtma işini yürütürdü. Hz. Ömer, ona \"efendimiz\" diye hitap eder, \"Ebû Bekir efendimiz Bilâl'i azat etti\" derdi. Böylece geçmişteki kölelik, sahâbîlerin gözünde onun değerini düşürmek şöyle dursun, sabrını daha da yücelten bir sebep oldu.",
          ],
          "ders": "Allah katında üstünlük renkte, soyda ve makamda değil, imanda ve takvâdadır."},
         {"baslik": "Hz. Selmân-ı Fârisî", "tarih": "Vefat: yaklaşık 35/655-656 (Medâin); 'Selmân-ı Hayr'",
          "metin": [
              "Selmân, İran'ın Cey (İsfahan) yöresinde, Mecûsî (ateşperest) bir ailede dünyaya geldi. Gerçek dini arama yolculuğu onu Hıristiyan rahiplerin yanına götürdü. Kaynaklarda anlatıldığına göre, Şam, Musul ve Nusaybin gibi yerlerde farklı rahiplerin hizmetinde bulundu ve her biri ona yeni bir peygamberin zuhur edeceğini, hurmalık bir ülkeye hicret edeceğini haber verdi.",
              "Bu arayış sırasında Arap tüccarlar tarafından kandırılıp köle olarak satıldı ve Medine'ye getirildi. Peygamberimiz (s.a.v.) Medine'ye hicret ettiğinde, Selmân onun peygamberlik alametlerini araştırdı. Peygamberimizin hediyeyi sadaka olarak kabul etmeyip yemesi, omuz arasındaki nübüvvet mührünü görmesi gibi işaretlerle onun gerçek peygamber olduğuna iman etti.",
              "Kölelikten kurtulması için efendisiyle bir anlaşma yaptı: üç yüz hurma fidanı dikip yetiştirecek ve kırk ukıyye altın verecekti. Peygamberimiz sahâbîlerden onun fidanlarına yardım etmelerini istedi, fidanları kendi eliyle dikti. Böylece Selmân hürriyetine kavuştu. Bedir ve Uhud'a köle olduğu için katılamadı; Hendek ve sonraki savaşlara ise hür olarak katıldı.",
              "Hendek Savaşı'nda (5/627) Medine'yi korumak için şehrin etrafına hendek kazılması fikri, Fars savaş usullerinden aşina olduğu bir yöntem olarak ona atfedilir. Peygamberimiz bu tavsiyeyi uygun buldu ve sahâbîler hendeği birlikte kazdı. Muhacirler ve Ensâr, Selmân'ın kendi saflarında yer alması için aralarında tartışınca, Peygamberimiz \"Selmân bizdendir, Ehl-i Beyt'tendir\" diye buyurdu; bu söz rivayet kaynaklarında yer alır.",
              "Hz. Ömer döneminde Medâin (Mâdâin) valisi oldu. Vali olduğu hâlde sade yaşadı, geçimini hurma yaprağından sepet örerek sağladı, maaşını sadaka olarak dağıttı. Ziyarete gelenler, onu çoğu zaman bir işte çalışırken buldular. İlim ve zühdüyle öne çıktı; Tevrat ve İncil'den bilgisi olduğu için ehl-i kitapla konuşmalarda faydalı olurdu.",
              "Hz. Osman döneminde, yaklaşık 35 (655-656) yılında Medâin'de vefat ettiği kabul edilir; bazı rivayetlerde daha geç bir tarih de verilmiştir. Kendisi uzun bir ömür sürmüştür. Gerçeği aramak için ülkesini, ailesini, rahatını geride bırakan Selmân, hayatı boyunca doğru bildiği yolda sabrın ve çalışmanın örneği oldu.",
              "Selmân'ın bilgeliği ve dürüstlüğü sahâbîler arasında sözü geçen biri olmasını sağladı. Hz. Ebû'd-Derdâ ile arasındaki kardeşlik ve ona gece namazı ile istirahatın dengesini öğütlediği, Peygamberimizin de \"Selmân doğru söylemiştir\" diye onayladığı rivayet Buhârî'de yer alır. Bu olay, ibadette aşırılığa kaçmadan, hakları yerli yerinde gözetmenin dinin ruhuna uygun olduğunu gösterir.",
          ],
          "ders": "Hakikati içtenlikle arayan insan, yolu ne kadar uzun olursa olsun, sonunda onu bulur."},
         {"baslik": "Hz. Ebû Zer el-Gıfârî", "tarih": "Vefat: 32/652 (Rebeze); zühd ve doğru sözlülüğüyle tanınır",
          "metin": [
              "Cündeb b. Cünâde, Gıfâr kabilesindendir ve Ebû Zer künyesiyle bilinir. Gıfârîler Mekke ile Şam arasındaki ticaret yolu üzerinde yaşardı. Cahiliye devrinde bile putlara tapmaktan uzak durduğu, tek Allah'a ibadet ettiği anlatılır. Mekke'de yeni bir peygamberin çıktığını duyunca kardeşi Üneys'i araştırmaya gönderdi, sonra kendisi Mekke'ye geldi.",
              "Buhârî'de anlatıldığına göre Ebû Zer, Mekke'de Peygamberimizle (s.a.v.) buluştu ve İslâm'ı kabul etti. İlk Müslümanlar arasındadır. Peygamberimiz ona, Müslüman olduğunu henüz gizlemesini ve kabilesine dönmesini söyledi. Ancak o, Kâbe'de yüksek sesle kelime-i şehâdet getirdi. Kureyşliler onu dövdüler; Abbas b. Abdülmuttalib, Gıfârîlerin ticaret yolunu hatırlatarak onu kurtardı. Ebû Zer, ertesi gün aynı şekilde tekrar ilan etti ve yine dövüldü.",
              "Sonra kabilesine döndü ve İslâm'ı anlattı. Gıfâr ve Eslem kabilelerinin birçok kişisi onun vesilesiyle Müslüman oldu. Peygamberimiz Medine'ye hicret ettikten sonra o da Medine'ye geldi ve Peygamberimizin yanında bulundu. Peygamberimiz onun hakkında şöyle buyurmuştur: \"Gök, yeryüzünde Ebû Zer'den daha doğru sözlü kimseyi gölgelememiştir.\" (Tirmizî)",
              "Tebük Seferi sırasında devesi yorulup yürüyemeyince, eşyasını sırtlayıp yaya olarak ordunun peşinden yetişmeye çalıştı. Peygamberimiz uzaktan yaklaşan bu yalnız yolcuyu görünce \"Ebû Zer olsun\" dedi; gelenin Ebû Zer olduğu anlaşılınca \"Allah Ebû Zer'e rahmet etsin; yalnız yürür, yalnız ölür, yalnız diriltilir\" diye buyurduğu rivayet edilir.",
              "Hz. Osman döneminde Şam'da ve Medine'de zenginlerin servet yığmasını eleştirdi; Tevbe sûresinin 34. âyetinde altın ve gümüşü biriktirip Allah yolunda harcamayanlara verilen uyarıyı hatırlattı. Bu görüşü bazı kimselerce tartışma konusu oldu. Rivayete göre Hz. Osman, ihtilafı büyütmemek için onu Medine yakınındaki Rebeze'ye yerleştirdi.",
              "Ebû Zer Hicri 32 (652) yılında Rebeze'de vefat etti. Rivayete göre vefat anında yanında yalnızca ailesi vardı; yoldan geçen bir kafile cenazesini kıldırıp defnetti. Hayatı boyunca sade yaşadı, hakkı söylemekten çekinmedi; dünya malına bağlanmamanın ve doğruluğun örneği olarak anılır.",
              "Hadis rivayetinde de önemli bir yeri vardır; Peygamberimizden pek çok hadis nakletmiştir. Peygamberimiz ona sık sık nasihatlerde bulunmuş, kendisine yalnızca hakkı söylemesini, kimseden bir şey istememesini ve yoksulları sevmesini öğütlemiştir. Bu tavsiyelerin onun karakterine kalıcı biçimde yerleştiği, hayatındaki sadelik ve cesaretten anlaşılır. Hz. Ömer döneminde de Şam'da bulundu.",
          ],
          "ders": "Doğruyu söylemek ve dünya malına gönül bağlamamak, imanın en açık alametlerindendir."},
         {"baslik": "Hz. Ammâr b. Yâsir", "tarih": "Şehâdet: 37/657 (Sıffîn); 'Tayyib ve Mutayyeb'",
          "metin": [
              "Ammâr b. Yâsir, annesi Sümeyye ve babası Yâsir ile birlikte İslâm'ın ilk Müslümanlarındandır. Yâsir Yemen'den Mekke'ye gelmiş, Mahzûm oğullarının himayesine girmişti. Ammâr'ın ailesi, Mekke'de ağır işkenceye uğrayan ilk Müslüman ailelerden biriydi.",
              "Müşrikler onları kızgın kumlara yatırıyor, dininden dönmeye zorluyordu. Peygamberimiz (s.a.v.) yanlarından geçerken, rivayete göre \"Sabredin ey Yâsir ailesi! Size vaadim cennettir\" buyurmuştur. Bu ailede annesi Sümeyye, Ebû Cehil'in saldırısıyla İslâm'ın ilk şehidi oldu; babası Yâsir de işkence sırasında vefat etti.",
              "Ammâr, işkence altında ağır baskıyla Peygamberimiz hakkında kötü sözler söylemek zorunda kaldı. Bu durumu üzülerek Peygamberimize anlattığında, kalbinin imanla dolu olduğu sorulunca \"İmanla dolu\" diye cevap verdi. Bunun üzerine Nahl sûresinin 106. âyeti indi. Âyet, kalbi imanla dolu olduğu hâlde zorla küfür sözü söyleyenin sorumlu tutulmayacağını bildirir.",
              "Hicretten sonra Medine'ye geldi. Mescid-i Nebevî'nin inşasında çalışan sahâbîler arasındaydı. Hz. Ammâr o gün iki kat tuğla taşıdı. Peygamberimiz onun sırtındaki tozu silerken \"Yazık Ammâr'a! Onu azgın bir grup öldürecek\" buyurmuştur. (Buhârî, Müslim)",
              "Bedir, Uhud, Hendek ve diğer gazvelerde Peygamberimizin yanındaydı. Peygamberimiz onun hakkında \"Ammâr baştan ayağa imanla doludur\" buyurmuştur. (Nesâî, İbn Mâce) Hz. Ömer döneminde bir süre Kûfe'de görev yaptı.",
              "Hz. Ali ile Hz. Muâviye arasındaki Sıffîn Savaşı'nda, Hz. Ali'nin safında yer aldı. Yaklaşık doksan yaşında olduğu rivayet edilen Hz. Ammâr, 37 (657) yılında burada şehit düştü. Hadisteki \"azgın grup\" sözünün onun şehâdetiyle gerçekleştiği, Müslümanlar arasındaki bu üzücü anlaşmazlıkta dikkate alınmıştır. Ammâr, sebat ve fedakârlığın örneği olarak hatırlanır.",
              "Peygamberimizin Ammâr'a gösterdiği sevgi ve güven dikkat çekicidir. Ammâr, Peygamberimizin evine girmek için izin isterken \"Tayyib ve mutayyeb (temiz ve temizlenmiş) Ammâr'a hoş geldin\" diye karşılandığı rivayet edilir. Bu söz, işkence altında bile imanını kaybetmeyen kişiye duyulan sevginin ifadesidir. Hz. Ammâr, Hz. Ömer'in Kûfe valiliği döneminde de sade yaşamayı sürdürdü.",
          ],
          "ders": "İman, en ağır sınav altında bile kalbi diri tutar; sabır sahipleri Allah'ın vaadine kavuşur."},
         {"baslik": "Hz. Hamza b. Abdülmuttalib", "tarih": "Şehâdet: 3/625 (Uhud); 'Seyyidü'ş-Şüheda', 'Esedullah'",
          "metin": [
              "Hamza b. Abdülmuttalib, Peygamberimizin (s.a.v.) amcasıdır. Yaşça ona yakındı ve süt kardeşi olduğu da rivayet edilir. Kureyş'in cesur ve sözü dinlenen kişilerindendi; avcılığı ve gücüyle tanınırdı. Güçlü kişiliği sayesinde \"Allah'ın aslanı\" anlamında \"Esedullah\" lakabıyla anıldı.",
              "İslâm'a girişi, nübüvvetin ikinci yılı civarında, rivayete göre şu olayla gerçekleşti: Ebû Cehil, Peygamberimize hakaret edip eziyet etmişti. Av dönüşü bu olayı duyan Hamza, öfkeyle Ebû Cehil'in bulunduğu yere gitti ve onu yayıyla vurdu. \"Ben de Muhammed'in dinindeyim\" dedi. Rivayete göre bu karar önce bir onur duygusuyla verilmişti; fakat kısa sürede kalbi imanla doldu ve samimi bir Müslüman oldu. Onun Müslüman oluşu, Kureyş'in Müslümanlara karşı tutumunu bir ölçüde çekinik hâle getirdi.",
              "Hicretle Medine'ye geldi. Bedir Savaşı'nda, Kureyş'in önde gelenlerinden Utbe b. Rebîa ve diğer müşrik liderlerle karşılaşan Müslüman saflarda öne çıktı. Savaşta gösterdiği cesaret, kaynaklarda ayrıca anılır.",
              "Uhud Savaşı'nda (3/625) ise müşrik ordusu intikam almak için gelmişti. Hamza, Kureyş saflarını yararak büyük kahramanlık gösterdi. Mekke'den gelen Habeşli köle Vahşî b. Harb, efendisi Cübeyr b. Mutʿim'in ona verdiği \"Hamza'yı öldürürsen hürsün\" sözüyle gizlenip bir mızrak fırlattı. Hamza şehit düştü. Bu olay, Buhârî'de Vahşî'nin kendi anlatımıyla yer alır. Savaş sonrasında Hind bint Utbe, onun cesedine saygısızlık etti.",
              "Peygamberimiz bu manzara karşısında çok üzüldü. Rivayete göre Hamza için ayrıca cenaze namazı kılındı ve Uhud şehitleriyle birlikte oraya defnedildi. Nahl sûresinin 126-127. âyetleri bu bağlamda anılır: karşılık verilecekse benzeri ölçüde olmalı, sabretmek ise daha hayırlıdır. Peygamberimiz öfkesine hâkim oldu ve intikam almaktan vazgeçti.",
              "Hamza hakkında \"Şehitlerin efendisi\" anlamında Seyyidü'ş-Şüheda unvanı rivayet edilir. Peygamberimiz onun vefatından sonra uzun süre hüzünle anmıştır. Hz. Hamza'nın hayatı, hakkı savunmada cesaretin, şehâdette imanın ve zulüm karşısında sabrın simgesi olarak kalmıştır.",
              "Hamza'nın şehâdeti, Peygamberimizi derinden sarsmıştı. Rivayete göre Medine'ye döndüğünde Hamza için ağlayan kimsenin olmadığını söylediğinde, Ensâr kadınları onun için yas tuttu. Peygamberimiz bundan sonra Uhud'a gelip şehitler için dua ederdi. Hz. Hamza'nın kızı Umâme'nin velayeti de sonradan sahâbîler arasında paylaşıldı. Mekke'nin fethinden sonra Vahşî Müslüman oldu; Peygamberimiz onu görünce çirkin bir yüzle bakmasını istememiştir.",
          ],
          "ders": "Hak yolunda cesaret, sabır ve vefa ile birleştiğinde şehâdet en yüce makama dönüşür."},
         {"baslik": "Hz. Mus'ab b. Umeyr", "tarih": "Şehâdet: 3/625 (Uhud); Medine'nin ilk muallimi",
          "metin": [
              "Mus'ab b. Umeyr, Mekke'nin en zengin ve gösterişli gençlerinden biriydi. Annesi Hünâs bint Mâlik, onu en pahalı kıyafetlerle, en güzel kokularla büyütmüştü. Mekke'de \"en şık genç\" olarak anılırdı. Fakat gerçeği arayan temiz kalbi, bu refahı geri bıraktırdı.",
              "Peygamberimizin Erkam b. Ebi'l-Erkam'ın evinde yaptığı toplantılarda İslâm'ı kabul etti. Başlangıçta annesinden ve ailesinden gizledi. Ancak ailesi öğrenince onu hapsettiler, mal ve imkânlarından yoksun bıraktılar. Mus'ab, inancından dönmedi. Kurtulunca Habeşistan'a hicret edenler arasında yer aldı, sonra Mekke'ye döndü.",
              "Akabe biatlarından sonra Medineli Müslümanlar, onlara İslâm'ı öğretecek biri istediler. Peygamberimiz (s.a.v.) bu görevi Mus'ab'a verdi. Medine'de Es'ad b. Zürâre'nin evinde kaldı ve Kur'an öğretti, namaz kıldırdı; bu yüzden \"Mukri\" (Kur'an öğreten) diye anıldı. Onun tebliği sayesinde Üseyd b. Hudayr ve Sa'd b. Muâz gibi önderler Müslüman oldu. Onların ardından Ensâr'ın büyük kısmı İslâm'a girdi.",
              "Mus'ab'ın sakin ve nazik üslubu bu başarıda etkili oldu. Hicretten önce Medine'de İslâm'ın yayılması, Peygamberimizin hicretine zemin hazırladı. Hicret sonrasında Peygamberimizin yanında Bedir ve Uhud'a katıldı.",
              "Uhud'da Müslüman ordunun sancağını taşıyordu. Rivayete göre sancağı son ana kadar bırakmadı. Sonunda şehit düştü. Savaşın ardından Peygamberimiz onu görünce şu âyeti okudu: \"Müminlerden öyle erler vardır ki Allah'a verdikleri sözde sadık kaldılar.\" (Ahzâb, 23)",
              "Buhârî'de, Habbâb b. Eret'ten anlatılan rivayete göre Mus'ab'ın kefeni olarak yalnızca küçük bir hırka bulundu. Başını örttüklerinde ayakları, ayaklarını örttüklerinde başı açıkta kalıyordu. Peygamberimiz başının örtülmesini, ayaklarının üstüne ise izhir otu konmasını emretti. Bir zamanlar en değerli giysileri giyen genç, şehit olduğunda kefenini zor tamamlayabildi; fakat Allah katında en yüksek makama kavuştu. Mus'ab'ın örneği, imanın dünya zevklerinden daha kıymetli olduğunu gösterir.",
              "Mus'ab'ın Medine'deki faaliyetinin ardından Peygamberimizin hicreti hazırlandı. Onun öğrettiği Kur'an dersleri, Medine'de İslâm'ın bütün evlere ulaşmasını sağladı. Rivayetlere göre ilk cuma toplantısını da Medine'de o kıldırmıştır. Ensâr, Peygamberimizi \"gönülden bir davetle\" karşıladıysa bunda onun sabırlı çalışmasının payı büyüktür. Şehit olduğunda yaklaşık kırk yaşındaydı ve geride mal bırakmamıştı.",
          ],
          "ders": "İnanmak, rahatı ve serveti terk etmeyi gerektirse bile, gerçek zenginlik imanda ve Allah'a verilen sözdedir."},
         {"baslik": "Hz. Cafer b. Ebî Tâlib", "tarih": "Vefat: 8/629 (Mûte); 'et-Tayyâr', 'Ebü'l-Mesâkîn'",
          "metin": [
              "Hz. Cafer, Peygamberimizin amcası Ebû Tâlib'in oğlu ve Hz. Ali'nin ağabeyidir. Peygamberimiz (s.a.v.) peygamberliğinin ilk yıllarında Mekke'de yetişti; İslâm'a ilk girenler arasında yer aldı. Eşi Hz. Esmâ bint Umeys de onunla birlikte Müslüman oldu. Müslümanlar Mekke'de ağır baskı gördüğünde Peygamberimiz, bir grubu Habeşistan'a göndermeye karar verdi. Cafer (r.a.) bu kafilenin başında idi.",
              "Habeşistan hükümdarı Necâşî, Kureyş'in gönderdiği elçilerle muhacirleri huzurunda karşılaştırdı. Müslümanlar adına konuşan Hz. Cafer'di. Cahiliye devrinde putlara tapıldığını, ölü eti yendiğini, zayıfın ezildiğini; Allah'ın içlerinden doğruluğu, emniyeti ve soyu bilinen bir peygamber gönderdiğini; bu peygamberin namazı, zekâtı, doğruluğu, akrabayı gözetmeyi ve komşu hakkını emrettiğini anlattı. Necâşî, Kur'an'dan bir bölüm okumasını isteyince Hz. Cafer Meryem sûresinin başından okudu. Kaynaklarda anlatıldığına göre Necâşî gözyaşlarına boğuldu ve Müslümanları Kureyş'e teslim etmedi.",
              "Hz. Cafer, Habeşistan'da yıllarca kaldı. Hayber'in fethedildiği sıralarda, hicretin 7. yılında (628-629) Medine'ye döndü. Peygamberimiz onu görünce çok sevindi; \"Hangisine daha çok sevineceğimi bilemiyorum, Hayber'in fethine mi, Cafer'in gelişine mi\" buyurdu. Rivayete göre alnından öptü. Yoksullara cömertliğiyle tanındığı için Ebû Hureyre onu \"miskinlerin (yoksulların) en hayırlısı\" diye anar; \"Ebü'l-Mesâkîn\" lakabı da buradan gelir.",
              "Hicretin 8. yılında Peygamberimiz, Şam sınırında Bizans'a bağlı güçlere karşı Mûte'ye bir ordu gönderdi. Komutan olarak Hz. Zeyd b. Hârise'yi tayin etti ve \"Zeyd şehit düşerse Cafer, o da düşerse Abdullah b. Revâha komuta etsin\" dedi. Zeyd şehit olunca sancağı Hz. Cafer aldı. Çarpışma kızışırken at'ından indiği, sancağı sağ eliyle tuttuğu, sağ eli kesilince sola aldığı, o da kesilince kollarıyla bağrına bastığı anlatılır. Sonunda şehit düştü. Abdullah b. Ömer, cenazesi bulunduğunda vücudunda ellisi aşkın kılıç ve ok yarası saydıklarını, hiçbirinin sırtında olmadığını nakleder (Buhârî).",
              "Peygamberimiz, savaşın haberini Medine'de vahiyle aldı ve gözyaşları içinde ashabına bildirdi. Cafer'in cennette iki kanadı olduğu, orada dilediği gibi uçtuğu rivayet edilir; bu yüzden \"et-Tayyâr\" (uçan) ve \"Zü'l-Cenâheyn\" (iki kanatlı) diye anıldı. Peygamberimiz, ailesi acılı olduğu için Cafer'in yakınlarına yemek yapılmasını ashabına tavsiye etti. Böylece taziye evine yemek götürmek güzel bir sünnet olarak yerleşti.",
              "Hz. Cafer'in hayatı, imanını açıkça ve vakurla ifade etmenin, kardeşliği ve yoksulları gözetmenin, davası uğrunda sonuna kadar direnmenin örneğidir.",
          ],
          "ders": "Hak bildiğini güzel ve açık bir dille anlatmak, gerektiğinde onun yolunda canını vermekten çekinmemek imanın gereğidir."},
         {"baslik": "Hz. Zeyd b. Hârise", "tarih": "Vefat: 8/629 (Mûte); 'Hibbü Resûlillâh'",
          "metin": [
              "Hz. Zeyd, Kelb kabilesindendir. Küçük yaşta Cahiliye döneminin kabileler arası baskınlarında esir alınıp köle olarak satıldı. Hz. Hatice'nin yeğeni Hakîm b. Hizâm onu satın aldı ve halasına armağan etti. Hz. Hatice de Zeyd'i, Peygamberimizle evlendikten sonra O'na bağışladı. Peygamberimiz (s.a.v.) onu azat etti. Böylece köle olarak girdiği evde evlat gibi sevildi.",
              "Babası Hârise ve amcası, oğullarının Mekke'de olduğunu duyunca fidye ile onu almaya geldiler. Peygamberimiz, Zeyd'e serbest bırakıldığını ve dilerse babasıyla gidebileceğini söyledi. Zeyd ise, \"Ben senin yanında bulduğum şeyi hiç kimsede bulamadım; seni kimseye değişmem\" dedi. Peygamberimiz onu Kâbe'ye götürüp herkesin önünde evlatlığı olarak ilan etti; babası da bu duruma razı olarak döndü. O günden sonra Zeyd, \"Zeyd b. Muhammed\" diye çağrıldı.",
              "Peygamberlik gelince Zeyd (r.a.) erkeklerden ilk iman edenlerden biri oldu. Hicretten sonra Medine'de Hz. Hamza ile kardeş ilan edildi. Bedir'e ve sonraki savaşların çoğuna katıldı; Peygamberimiz onu birçok seriyyede komutan tayin etti. Hz. Âişe, Peygamberimiz onu bir orduda görevlendirdiği zaman kendisinden sonra başka birini değil de onu komutan yapacağını bildirdiğini aktarır. Bu, Zeyd'in güvene ve liyakata dayalı yerini gösterir.",
              "Ahzâb sûresinin 5. âyeti evlatlıkların kendi babalarının adıyla anılmasını emredince Zeyd, \"Zeyd b. Hârise\" adını aldı. Aynı sûrenin 37. âyetinde Zeyd'in adı doğrudan geçer; Kur'an'da adıyla anılan tek sahâbî odur. Peygamberimizin halası kızı Zeynep bint Cahş ile yaptığı evlilik uzun sürmedi; evlilik ve evlatlık konusundaki cahiliye geleneklerinin kaldırılmasında bu olay vesile oldu. Zeyd'in oğlu Üsâme de Peygamberimizin çok sevdiği bir kişi olarak bilinir.",
              "Hicretin 8. yılında Mûte'ye gönderilen ordunun komutanlığı Peygamberimiz tarafından Zeyd'e verildi. Bu görev, eski bir köle olan Zeyd'in İslâm'da ulaştığı yüksek mevkiyi gösterir. Sancağı taşırken düşmanın ortasına dalıp savaştı ve ok ile mızrak darbeleriyle şehit düştü. Peygamberimiz, şehadet haberini alınca gözyaşı döktü. Yaklaşık elli beş yaşında olduğu aktarılır.",
              "Hz. Zeyd'in hayatı, İslâm'da üstünlüğün soy ve servetle değil, iman, sadakat ve takvâ ile ölçüldüğünü açıkça gösterir.",
          ],
          "ders": "Allah katında değer, soy ve servetle değil; iman, sadakat ve güvenilirlikle kazanılır."},
         {"baslik": "Hz. Ebû Eyyûb el-Ensârî", "tarih": "Vefat: 52/672 civarı (İstanbul); Hâlid b. Zeyd",
          "metin": [
              "Asıl adı Hâlid b. Zeyd olan Hz. Ebû Eyyûb, Medine'nin Hazrec kabilesine mensup Neccâroğulları'ndandır. Peygamberimiz Medine'ye hicret etmeden önce gerçekleşen Akabe biatlerinde bulunan ilk Müslümanlar arasında yer aldığı belirtilir. Bedir, Uhud, Hendek dahil Peygamberimizle birlikte bütün savaşlara katıldı.",
              "Onu tarihe geçiren olay, Peygamberimizin hicretten sonra Medine'ye girişidir. Medineliler Peygamberimizi evlerine almak için deveyi çevreliyor, her biri \"Bizim yanımızda kal\" diyordu. Peygamberimiz, \"Devenin yolunu açın, o emir almıştır\" buyurdu. Deve bugünkü Mescid-i Nebevî'nin bulunduğu yerde çöktü, ardından kalkıp biraz yürüdü ve tekrar aynı yere geri dönüp çöktü. Peygamberimiz, \"Akrabalarımızdan hangisinin evi daha yakın?\" diye sorunca Ebû Eyyûb, \"Benim evim, işte kapısı\" dedi. Peygamberimiz onun evine misafir oldu.",
              "Rivayete göre ev iki katlıydı. Ebû Eyyûb, Peygamberimizin altında bulunmaktan çekinip üst kata çıkmasını istedi. Peygamberimiz ise gelenlerin kolay ulaşabilmesi için alt katı uygun gördü. Bir gece Ebû Eyyûb'un su testisi kırıldı; suyun Peygamberimizin üzerine damlamasından korkarak kendi giysisiyle suyu kuruttu. Sonunda Peygamberimiz üst kata geçti. Peygamberimiz Mescid-i Nebevî ve odalar tamamlanıncaya kadar, yaklaşık yedi ay bu evde kaldı. Ebû Eyyûb ev sahibi olmanın sorumluluğunu bu süre boyunca adeta bir ibadet gibi yerine getirdi.",
              "Peygamberimizin vefatından sonra da cihad ruhunu kaybetmedi. Hz. Ali döneminde onun yanında yer aldı; Hâricîlere karşı da Hz. Ali'nin safındaydı. Tevbe sûresindeki \"Hafif de olsanız, ağır da olsanız savaşa çıkın\" (Tevbe, 41) âyetini yaşlılığında bile kendine hitap sayarak deniz ve kara seferlerine katılmaya devam etti.",
              "Muâviye döneminde, yaklaşık 52/672 yılında İstanbul'a düzenlenen sefere komutan olarak değil, sıradan bir gazi olarak katıldı. Kuşatma sırasında hastalandı. Ordu komutanı Yezîd ona vasiyetini sorduğunda, ölürse cenazesinin düşman topraklarında ilerleyebildikleri kadar götürülüp oraya gömülmesini istedi. Vasiyeti yerine getirildi ve kabri surların yakınına yapıldı. Sonraki yüzyıllarda kabri Müslümanlarca ziyaret edildi; İstanbul'un fethinden sonra yeniden bulunduğu ve üzerine türbe inşa edildiği bilinir. Bugün Eyüpsultan semti onun adını taşır.",
              "Hz. Ebû Eyyûb, misafirperverliğin, Peygamberimize duyulan saygı ve sevginin, yaşlılıkta bile ümmet için çalışmanın güzel örneğidir.",
          ],
          "ders": "Misafire hürmet ve Allah yolunda gayret, yaş ilerlese de bırakılmayan bir imanın alametidir."},
         {"baslik": "Hz. Sa'd b. Muâz", "tarih": "Vefat: 5/627 (Medine); Evs kabilesi reisi",
          "metin": [
              "Hz. Sa'd, Medine'de Evs kabilesinin Abdüleşhel kolunun reisiydi. Peygamberimiz hicretten önce Mus'ab b. Umeyr'i Medine'ye öğretmen olarak göndermişti. Mus'ab, Esad b. Zürâre'nin evinde insanlara Kur'an okuyor, İslâm'ı anlatıyordu. Rivayete göre Sa'd, aynı kabileden Useyd b. Hudayr'ı Mus'ab'ı uyarmak için gönderdi. Useyd, Mus'ab'ı dinleyince Müslüman oldu. Ardından Sa'd bizzat gelip Mus'ab'ı dinledi ve o da iman etti.",
              "Sa'd, kabilesinin yanına dönüp, \"Ey Abdüleşhel oğulları, aranızda beni nasıl bilirsiniz?\" diye sordu. \"Sen bizim efendimiz, en isabetli düşünenimiz, en hayırlı kişimizsin\" cevabını alınca, \"O halde sizin erkeklerinizle de kadınlarınızla da konuşmam, Allah'a ve Resûlüne iman edinceye kadar bana haramdır\" dedi. Aktarıldığına göre akşama kadar kabilede Müslüman olmayan kalmadı. Bu olay Medine'de İslâm'ın yayılmasında dönüm noktalarından biridir.",
              "Bedir Savaşı öncesinde Peygamberimiz Medineli Müslümanlara danışınca Sa'd, ensar adına şöyle dedi: \"Seni tasdik ettik, getirdiğin hakikate şahitlik ettik. Dilersen denize bile dalsan, biz de seninle dalarız.\" Bu söz Peygamberimizi çok sevindirdi. Uhud'da da Peygamberimizin yanından ayrılmayanlar arasındaydı. Hendek Savaşı'nda ise kolundaki damardan bir okla yaralandı.",
              "Hendek'ten sonra Beni Kurayza yahudileri antlaşmayı bozdukları için kuşatıldı. Teslim olurlarken Evs kabilesine mensup eski müttefikleri adına şefaat ettiler ve kendi seçtikleri hakem olarak Sa'd'ı gösterdiler. Peygamberimiz de bunu kabul etti. Sa'd yaralı hâlde getirilip hükmünü verdi. Peygamberimiz, \"Sen Allah'ın hükmüyle hüküm verdin\" buyurdu. Kurayza hakkındaki hüküm, onların Tevrat'ta kendilerine ait olan hükümle ve ihanetin cezasıyla ilgili olarak değerlendirilir.",
              "Sa'd'ın yarası ağırlaşınca Peygamberimiz Mescid'de onun için bir çadır kurdurdu, yarasıyla yakından ilgilendi. Rivayete göre Sa'd, Allah'a Kurayza meselesi bitinceye kadar canını almamasını dua etmişti. Kısa süre sonra vefat etti; yaklaşık otuz yedi yaşındaydı. Buhârî ve Müslim'de Peygamberimizin, \"Sa'd b. Muâz'ın ölümü üzerine Rahmân'ın arşı sarsıldı\" buyurduğu nakledilir. Peygamberimiz onun için, \"Sa'd'ın cennetteki mendilleri bu elbiselerden daha güzeldir\" de demiştir (Buhârî).",
              "Hz. Sa'd'ın hayatı, bir liderin doğru yola kendisi girip topluluğunu da ikna ile bu yola çağırmasının, hakem olarak adaletle hükmetmenin örneğidir.",
          ],
          "ders": "Bir toplumun hayrı, önce lidere ve onun bildiği hakikati samimiyetle paylaşmasına bağlıdır."},
         {"baslik": "Hz. Abdullah b. Mes'ûd", "tarih": "Vefat: 32/652-653 (Medine); 'Kur'an'ın âlimi'",
          "metin": [
              "Hz. Abdullah, Hüzeyl kabilesindendir. Mekke'de, Ukbe b. Ebî Muayt'ın koyunlarını güden yoksul bir gençti. Peygamberimiz ve Hz. Ebû Bekir bir gün susuzluk içinde yanına geldiler; koyunlar emanet olduğu için süt veremeyeceğini söyledi. Peygamberimiz henüz sağılmamış bir koyunun memesini sıvazlayınca süt geldi. Abdullah bu olayın ardından İslâm'a girdi. İlk Müslümanlardan biri olduğu, yaklaşık altıncı kişi olduğu nakledilir.",
              "Mekke'de Müslümanlar zayıf ve korkaktılar; Kur'an'ı Kâbe yanında açıkça okumaya kimse cesaret edemiyordu. Abdullah, \"Ben okuyacağım\" dedi. Kâbe'nin yanına gidip Rahmân sûresini yüksek sesle okudu. Kureyşliler yüzüne vurup onu yaraladılar; o ise, \"Allah'ın bu düşmanları gözümde hiç bu kadar küçük görünmemişti\" diyerek tekrar okumak istedi. Daha sonra Habeşistan'a, ardından Medine'ye hicret etti.",
              "Medine'de Peygamberimize yakın hizmet etti: misvakini, ayakkabısını, abdest suyunu hazırlar, yolculukta yanında olurdu. Peygamberimiz ona evine girme izni vermişti. Bedir'de, ağır yaralı olan Ebû Cehil'in başını kesmesi rivayet edilir. Bacakları incecikti; bir defa ağaca çıkarken ashap güldü, Peygamberimiz ise, \"Bacakları Uhud dağından daha ağırdır, mizanda\" buyurdu.",
              "Asıl ünü Kur'an ilmindendir. Peygamberimiz, \"Kur'an'ı dört kişiden öğrenin\" buyurup ilk olarak Abdullah b. Mes'ûd'u zikretti (Buhârî). Kendisi, yetmiş küsur sûreyi doğrudan Peygamberimizden öğrendiğini söylerdi. Peygamberimizin huzurunda Nisâ sûresini okurken, \"O zaman halleri nice olur?\" (Nisâ, 41) âyetine geldiğinde Peygamberimiz, \"Şimdilik yeter\" dedi; gözlerinden yaşlar akıyordu. Bu, onun okuyuşunun etkisini gösterir.",
              "Hz. Ömer döneminde Kûfe'ye öğretmen ve beytülmal sorumlusu olarak gönderildi. Orada fıkıh ve Kur'an eğitiminin merkezi hâline gelen bir ilim çevresi oluşturdu; sonraki fıkıh ekollerinin Kûfe temelleri bu çevreye dayandırılır. Hz. Osman döneminde Medine'ye çağrıldı ve hastalanıp hicretin 32. yılında vefat etti. Cenazesine Hz. Osman'ın kıldırdığı rivayet edilir ve Bakî Mezarlığı'na defnedildi.",
              "Hz. Abdullah b. Mes'ûd, tevazu ile ilmi birleştirmenin, yoksulluktan Kur'an hizmetine yükselmenin örneğidir.",
          ],
          "ders": "İlim ve ihlâs, bir çobanı bile ümmetin öğretmeni yapabilir; Allah değeri makamla değil, gayretle verir."},
         {"baslik": "Hz. Abdullah b. Abbâs", "tarih": "Vefat: 68/687-688 (Tâif); 'Hibrü'l-Ümme', 'Tercümânü'l-Kur'ân'",
          "metin": [
              "Hz. Abdullah, Peygamberimizin amcası Abbâs'ın oğludur. Hicretten yaklaşık üç yıl önce, Mekke'de Müslümanların Şi'b-i Ebî Tâlib'te kuşatıldığı dönemde doğdu. Peygamberimiz vefat ettiğinde henüz on üç yaş civarındaydı. Buna rağmen çocukluğundan itibaren Peygamberimizin evine ve yanına yakın bulunarak ilim tahsil etti.",
              "Peygamberimiz, onun için dua etti. Buhârî'de, Peygamberimizin onu göğsüne bastığı ve \"Allah'ım, ona hikmeti öğret\" diye dua ettiği anlatılır; başka bir rivayette \"dinde anlayış ver ve te'vili (Kur'an'ın yorumunu) öğret\" buyurur. Bu dua onun hayatının yönünü belirledi. Hz. Meymûne'nin evinde Peygamberimizin gece namazını gözlemek için bir gece orada kalması ve Peygamberimizin onu namazda sağına çekmesi, Buhârî'de geçen meşhur olaylardandır.",
              "Peygamberimizin vefatından sonra, sahâbenin ileri gelenlerinden ilim öğrenmeye devam etti. Rivayete göre bir ensarlı gence, \"Haydi, Peygamberin ashabına gidip soralım, onlar çok\" dendiğinde, \"Sen, insanlar sana ihtiyaç duyarken mi?\" diyerek güçlü bir ilim talebi gösterdi; bazen bir hadis için bir sahâbînin kapısında günlerce beklerdi. Kapı eşiğinde rüzgârın üstüne toz savurmasına bile razı oldu.",
              "Hz. Ömer, Bedir ehlinin ileri gelenlerinin yer aldığı meclislerine onu da çağırırdı. Bazıları itiraz edince Ömer, Nasr sûresinin anlamını sordu. Büyükler susunca İbn Abbâs, bunun Peygamberimizin ecelinin yaklaştığına işaret olduğunu söyledi. Ömer, \"Ben de bundan başkasını bilmiyorum\" dedi (Buhârî). Bu olay, gençliğine rağmen âyetleri derinlemesine anlama gücünü gösterir.",
              "Hz. Ali döneminde Cemel ve Sıffîn'de onun yanında yer aldı, bir süre Basra valiliği yaptı. Hayatının sonlarına doğru gözlerini kaybetti ve Tâif'e yerleşti. Burada ders halkaları kurdu; bazı günlerde tefsir, bazı günlerde fıkıh, bazı günlerde Arap şiiri ve savaş tarihi anlatırdı. Çok sayıda hadis rivayet etti. Hicretin 68. yılında yaklaşık yetmiş bir yaşında vefat etti.",
              "Hz. İbn Abbâs, ilim peşinde gösterilen sabrın ve Peygamberimizin duasına mazhar olmanın örneğidir.",
          ],
          "ders": "İlim gençlikte başlayan sabırlı bir arayıştır; ilim peşinde koşan kişiye Allah anlayış kapılarını açar."},
         {"baslik": "Hz. Ebû Hureyre", "tarih": "Vefat: 57-59/676-679 (Medine); Abdurrahman b. Sahr (en yaygın görüş)",
          "metin": [
              "Hz. Ebû Hureyre, Yemen'deki Devs kabilesindendir. Cahiliye devrindeki adı hakkında farklı görüşler olmakla birlikte, en yaygın kabul gören \"Abdurrahman b. Sahr\" ismidir. \"Ebû Hureyre\" (küçük kedi babası) lakabını, bir kedi yavrusuyla oynamasından aldığı nakledilir. Yetim büyümüş, yoksul bir gençti.",
              "Müslüman olan Devs kabilesinden Tufeyl b. Amr ile ilişkisi sayesinde İslâm'la tanıştığı söylenir. Hicretin 7. yılında, Hayber'in fethi sıralarında Medine'ye gelip Peygamberimize bağlandı. Müslüman olmak için en büyük engel, henüz müşrik olan annesiydi. Annesi bir gün Peygamberimiz hakkında üzücü sözler söyleyince Ebû Hureyre ağlayarak Peygamberimize geldi. Peygamberimiz, annesinin hidayeti için dua etti. Eve döndüğünde annesi abdest alıp \"Şehadet ederim ki Allah'tan başka ilah yoktur\" diyordu (Müslim).",
              "Medine'de Mescid-i Nebevî'nin Suffe denilen kısmında kalan fakir ashaptan biri oldu. Peygamberimizden ayrılmayı hiç istemiyordu. Ticaretle ya da ziraatle meşgul olan diğer ashabın aksine, karnını doyurmak şartıyla Peygamberimizin yanında kalıyor, söylenenleri dinleyip ezberliyordu. Zaman zaman açlıktan bayıldığını kendisi anlatır. Bu fedakârlık sayesinde Peygamberimizin sözlerini en çok nakleden sahâbî oldu.",
              "Bir gün Peygamberimize, bir şeyleri unuttuğunu söyleyince Peygamberimiz, ridasını yaymasını söyledi, eliyle bir şey toplar gibi yapıp ridayı toplamasını istedi. Ebû Hureyre sonra hiçbir şey unutmadığını anlatır (Buhârî). Hadis kaynaklarında 5.000'in üzerinde rivayeti olduğu belirtilir. Çok hadis rivayet etmesi hakkında yöneltilen eleştirilere, \"Muhacirleri çarşıdaki alışverişleri, ensarı da tarlaları meşgul ederken ben karnım tok olduğu sürece Peygamberimizin yanından ayrılmazdım\" diye cevap verirdi.",
              "Hz. Ömer döneminde Bahreyn valiliği yaptı; daha sonra Muâviye ve Mervan zamanlarında Medine'de vekâlet görevlerinde bulundu. Valiyken bile kendi yakacağını sırtlanıp çarşıdan geçerdi; \"Emîr'e yol açın\" derdi. İbadete çok düşkündü; evde ailesiyle geceyi üçe bölüp nöbetleşe ibadet ederlerdi. Hicretin 57-59. yılları arasında, yaklaşık yetmiş sekiz yaşında vefat etti ve Bakî'de defnedildi.",
              "Hz. Ebû Hureyre'nin hayatı, yoksulluğa rağmen ilme tutunmanın, annesine iyilik etmenin ve Peygamberimizin sözlerini ümmete ulaştırmanın örneğidir.",
          ],
          "ders": "Maddî imkânsızlık ilme engel değildir; sevgi, sabır ve ihlâsla öğrenen kişi bütün bir ümmete hizmet edebilir."},
         {"baslik": "Hz. Muâz b. Cebel", "tarih": "Vefat: 18/639 (Amvâs tâunu, Şam); 'Helâl ve haramı en iyi bilen'",
          "metin": [
              "Hz. Muâz, Medine'nin Hazrec kabilesindendir. Genç yaşta, ikinci Akabe biatinde Müslüman olanlar arasında yer aldı. Hicretten sonra Peygamberimizle birlikte Bedir'den başlayarak bütün savaşlara katıldı. Yakışıklı, cömert, yumuşak huylu ve zeki biri olarak tanıtılır.",
              "Peygamberimiz onun ilmini ve anlayışını çok takdir etti. Tirmizî'de geçen bir hadiste, \"Ümmetimin helâl ve haramı en iyi bilen kişisi Muâz b. Cebel'dir\" buyurduğu nakledilir. Buhârî'de ise Kur'an'ı öğrenmesi gereken dört kişiden biri olarak zikredilir. Bu itibarın sebebi, anlamayı ezberden önde tutması, olayların ardındaki hikmeti kavramasıydı.",
              "Bir gün Peygamberimiz, Muâz'ın elinden tutup, \"Ey Muâz, vallahi ben seni seviyorum\" buyurdu ve ona her namazdan sonra \"Allah'ım, seni anmaya, sana şükretmeye ve sana güzel ibadet etmeye bana yardım et\" diye dua etmesini tavsiye etti (Ebû Dâvûd). Başka bir seferde merkebin üzerinde Peygamberimizin arkasında otururken, \"Allah'ın kulları üzerindeki hakkı, kulların Allah üzerindeki hakkı nedir biliyor musun?\" diye sordu. Muâz bilmediğini söyleyince, Allah'ın kullar üzerindeki hakkının O'na ortak koşmadan kulluk etmek, kulların Allah üzerindeki hakkının da ortak koşmayanlara azap etmemesi olduğunu açıkladı (Buhârî, Müslim).",
              "Hicretin 10. yılında Peygamberimiz onu Yemen'e vali ve öğretmen olarak gönderdi. Yola çıkarken ona nasıl hüküm vereceğini sordu. Muâz, sırasıyla Allah'ın kitabına, sonra Resûlün sünnetine, bulamazsa kendi görüşüne göre hüküm vereceğini söyledi. Peygamberimiz bu cevaptan memnun kaldı. Bu rivayet ictihadın dayanağı olarak anılır; ancak senedi hadis âlimlerince tartışılmıştır, buna rağmen içeriği ümmetin uygulamasıyla uyumlu kabul edilir. Muâz'a ayrıca yumuşak davranması, kolaylaştırması, müjdelemesi ve nefret ettirmemesi tavsiye edildi.",
              "Peygamberimizin vefatından sonra Medine'ye döndü; Hz. Ömer döneminde Şam'a gönderilip halkı eğitti. Ebû Ubeyde b. Cerrâh'ın vefatı üzerine Şam'da komutanlık ve valilikle görevlendirildi. Aynı yıl Amvâs'ta görülen büyük tâun salgınında hastalandı ve hicretin 18. yılında, otuzlu yaşlarının ortasında vefat etti. Ölüm hâlinde bile Allah'a olan şevkini ifade eden sözler söylediği anlatılır. Oğulları da aynı salgında vefat etmişti.",
              "Hz. Muâz, gençliğiyle ilim, zekâ ve takvâyı birleştirmenin; bilgisini halkın hizmetine sunmanın örneğidir.",
          ],
          "ders": "İlim, anlayış ve yumuşak huy bir araya geldiğinde, genç yaşta bile bir toplumun rehberi olunabilir."},
         {"baslik": "Hz. Hâlid b. Velîd", "tarih": "Vefat: 21/642 (Humus); 'Seyfullah' (Allah'ın kılıcı)",
          "metin": [
              "Hz. Hâlid, Mekke'nin soylu Mahzûmoğulları kabilesindendir. Kureyş'in süvari komutası ve harp işleri bu ailede idi. Cahiliye devrinde Peygamberimize karşı savaşan Kureyş ordularının en yetenekli komutanlarındandı. Uhud'da, okçuların yerlerini terk ettiği anı fark ederek Müslümanları arkadan kuşattı. Bu manevra, savaşın seyrini değiştirdi.",
              "Hudeybiye sırasında Mekke'nin öncü süvarisine komuta ediyordu. Müslümanların namaz kıldığı sırada saldırma fırsatı bulamamış olması, ona bir şeylerin farklı olduğunu düşündürdü. Hicretin 8. yılı başlarında Medine'ye gelerek Müslüman oldu; Amr b. Âs ve Osman b. Talha da aynı sıralarda Müslümanlığı seçti. Peygamberimiz onları sevinçle karşıladı ve geçmişte yaptıklarını hatırlatmadı. Hâlid, geçmişteki düşmanlıkları için Peygamberimizden af dilemesini istedi; Peygamberimiz, İslâm'ın önceki günahları sildiğini söyledi.",
              "Hicretin 8. yılında Mûte'de önce Zeyd, Cafer ve Abdullah b. Revâha şehit düşünce sancağı Sâbit b. Akram aldı ve Hâlid'e verdi. Hâlid ordunun dağılmasına izin vermedi; düşmana karşı öyle çarpıştı ki elinde dokuz kılıcın kırıldığı Buhârî'de anlatılır. Savaş alanındaki durumu Medine'de bildiren Peygamberimiz, \"Sonunda sancağı Allah'ın kılıçlarından bir kılıç aldı ve Allah onlara fetih nasip etti\" buyurdu. \"Seyfullah\" lakabı buradan gelmektedir. Ordunun düzenli geri çekilmesini sağladığı kaynaklarda belirtilir.",
              "Mekke'nin fethinde bir kolun komutanıydı. Daha sonra Huneyn ve diğer görevlerde yer aldı. Cüzeyme kabilesine gönderildiği seferde, kabilenin teslim olurken söylediği sözleri yanlış anlayıp bazı kişileri öldürdü. Peygamberimiz bu olaya üzülerek, \"Allah'ım, Hâlid'in yaptığından sana sığınırım\" buyurdu ve diyet ödenmesini sağladı. Bu olay, Peygamberimizin adalet konusundaki hassasiyetini ve Hâlid'in de bu uyarıdan ders çıkardığını gösterir.",
              "Hz. Ebû Bekir döneminde mürtedlere karşı savaşlarda, Yemâme'de, ardından Irak'ta ve Şam'da Müslüman ordularının başarılarında büyük rol oynadı. Yermük Savaşı'nda (15/636) Bizans ordusuna karşı komutayı üstlendi. Hz. Ömer, Hâlid'i Şam komutanlığından alıp yerine Ebû Ubeyde'yi tayin etti. Hâlid bu karara itirazsız uydu ve sıradan bir asker olarak hizmet etmeye devam etti. Ömer'in kararındaki gerekçe hakkında kaynaklarda farklı yorumlar vardır; en bilineni, halkın zaferi komutana değil Allah'a bağlamasını istemesidir.",
              "Hicretin 21. yılında Humus'ta hastalıktan vefat etti. Kaynaklarda, ölüm döşeğinde vücudunda kılıç, ok ve mızrak yarası olmayan bir karış yer bulunmadığını, buna rağmen şehit olamadığı için üzüldüğünü söylediği nakledilir. Bu sözler rivayete dayanır; ancak hayatının tamamını Allah yolunda geçirdiği bilinmektedir.",
              "Hz. Hâlid'in hayatı, geçmişteki hatalara rağmen samimi tevbe ile yeni bir sayfa açılabileceğini ve yeteneğin doğru yolda kullanılmasının örneğidir.",
          ],
          "ders": "Samimi tevbe geçmişi siler; yetenek doğru yola çevrilirse ümmetin hayrına kılıçtan daha keskin olur."},
         {"baslik": "Hz. Hatice bint Huveylid", "tarih": "Vefat: hicretten yaklaşık 3 yıl önce (Mekke); 'Ümmü'l-Mü'minîn', 'et-Tâhire'",
          "metin": [
              "Hz. Hatice, Mekke'nin soylu ailelerinden Esed oğullarından, Huveylid'in kızıdır. Dürüstlüğü, aklı ve ahlâkıyla tanındığı için Cahiliye döneminde bile kendisine \"Tâhire\" (tertemiz) denmiştir. Ticaretle uğraşan, malını güvendiği kişilere emanet edip kâr ortaklığı yaptıran varlıklı bir hanımdı. Genç Muhammed'in (s.a.v.) \"el-Emîn\" olarak bilinen doğruluğunu duyunca ona ticaret kervanı emanet etti; yolculuktan dönüşte anlatılan güzel ahlâk ve güvenilirlik onu derinden etkiledi.",
              "Evlilik teklifi Hz. Hatice'nin tarafından geldi ve Peygamberimiz (s.a.v.) amcalarının da uygun görmesiyle kabul etti. Evlendiklerinde Peygamberimiz yirmi beş yaşındaydı; Hz. Hatice'nin yaşı hakkında en yaygın rivayet kırktır. Bu evlilikten Kâsım, Abdullah, Zeynep, Rukiyye, Ümmü Gülsüm ve Fâtıma dünyaya geldi. Peygamberimiz (s.a.v.) Hz. Hatice hayattayken başka bir hanımla evlenmedi.",
              "Hira Mağarası'nda ilk vahiy geldiğinde Peygamberimiz (s.a.v.) heyecanla ve titreyerek eve döndü ve \"Beni örtün\" dedi. Buhârî'de anlatıldığına göre Hz. Hatice onu şu sözlerle teselli etti: \"Allah'a yemin olsun ki Allah seni asla utandırmaz. Sen akrabanı gözetirsin, yükü ağır olanın yükünü taşırsın, yoksula verirsin, misafiri ağırlarsın, hak yolunda gelen musibetlerde yardım edersin.\" Ardından amcasının oğlu, Hıristiyanlık ve eski kitapları bilen Varaka b. Nevfel'e götürdü; Varaka gelenin Allah'ın elçisi olduğunu söyledi.",
              "İslâm'a ilk giren kişi Hz. Hatice'dir. Daha kimse inanmazken o tasdik etti, malını ve gücünü bu yolda harcadı. Peygamberimiz (s.a.v.) sonraki yıllarda bunu unutmadı: \"Herkes beni yalanlarken o bana inandı; herkes beni mahrum ederken o malıyla bana destek oldu.\" buyurmuştur. Müşriklerin Haşimoğulları'na uyguladığı üç yıllık boykot sırasında Şi'bü Ebî Tâlib'de yaşanan açlık ve sıkıntıya da o, yaşına rağmen sabırla katlandı.",
              "Hz. Hatice, boykotun sona ermesinden kısa süre sonra, hicretten yaklaşık üç yıl önce Ramazan ayında vefat etti; yaşının altmış beş civarında olduğu rivayet edilir. Aynı yıl amcası Ebû Tâlib'in de vefatı sebebiyle bu seneye \"hüzün yılı\" (Âmü'l-Hüzn) denir. Mekke'deki Hacûn'a defnedildi.",
              "Hz. Hatice'nin hayatı, evlilikte karşılıklı güven ve destek anlayışının da güzel bir örneğidir. Peygamberimiz onun vefatından sonra da yıllarca onu hayırla andı; kesilen koyunun etinden Hatice'nin dostlarına gönderirdi. Bu vefa, onun yalnızca eşi değil, davanın ilk ve en güçlü destekçisi olduğunu gösterir. İslâm tarihinde kadınların ilk Müslüman, ilk destekçi ve ilk fedakâr olarak yer alması, onun açtığı yolun devamıdır.",
              "Buhârî ve Müslim'de bildirildiğine göre Cebrâil (a.s.) Peygamberimize gelerek Hz. Hatice'ye Rabbinden ve kendisinden selâm iletmesini, ona cennette içi boş inciden bir ev müjdelemesini söylemiştir. Hz. Âişe, diğer hanımlara hiç kıskançlık duymadığı hâlde Hz. Hatice'yi çok anılması sebebiyle kıskandığını itiraf etmiştir; çünkü Peygamberimiz onu daima vefa ve sevgiyle anardı.",
          ],
          "ders": "Gerçek vefa, zor günde inanmak, destek olmak ve sevdiklerinin ardından da onları iyilikle anmaktır."},
         {"baslik": "Hz. Fâtıma bint Muhammed", "tarih": "Vefat: Hicret'in 11. yılı, Medine (Peygamberimizden yaklaşık altı ay sonra); 'ez-Zehrâ', 'Seyyidetü Nisâi Ehli'l-Cenne'",
          "metin": [
              "Hz. Fâtıma, Peygamberimiz (s.a.v.) ile Hz. Hatice'nin en küçük kızıdır. Doğum yılı hakkında rivayetler farklıdır; peygamberlikten birkaç yıl önce Mekke'de doğduğu yaygın kabul görür. Çocukluğunda annesinin yanında, Mekke'nin zor günlerini ailesiyle yaşadı. Müşrikler Peygamberimize eziyet ederken küçük Fâtıma'nın babasının başındaki ve yüzündeki kiri temizleyip gözyaşları içinde ona şefkat gösterdiği rivayet edilir. Bu sebeple Peygamberimizin ona \"Ümmü Ebîhâ\" (babasının annesi gibi) denmiştir.",
              "Annesini kaybettikten sonra babasına daha çok bağlandı ve hicretle birlikte Medine'ye geldi. Hicretin ikinci yılında Hz. Ali (r.a.) ile evlendi. Mehir olarak Hz. Ali'nin zırhının satılmasından elde edilen para kullanıldı. Yeni evin eşyaları çok sadeydi; Hz. Fâtıma evin işlerini bizzat kendisi görürdü. Buhârî ve Müslim'de anlatıldığına göre değirmen taşı elini nasır etmiş, kırba taşımaktan sırtında iz kalmıştı. Bir hizmetçi isteyip babasına gittiğinde Peygamberimiz ona, yatmadan önce otuz üç defa sübhânallah, otuz üç defa elhamdülillâh ve otuz dört defa Allahu ekber demesini tavsiye etti; bu zikre bugün \"Fâtıma tesbihi\" denir.",
              "Hz. Ali ile evliliklerinden Hasan, Hüseyin, Zeynep ve Ümmü Gülsüm dünyaya geldi. Peygamberimizin soyu onun evlatları yoluyla devam etti. Hz. Fâtıma, babasıyla ilişkisinde son derece samimiydi. Hz. Âişe, yürüyüşü ve konuşmasıyla Peygamberimize en çok benzeyen kişinin Fâtıma olduğunu söylemiştir. Peygamberimiz ona gelince ayağa kalkar, onu öper ve yerine oturturdu. Buhârî'de geçen hadiste, \"Fâtıma benden bir parçadır; onu üzen beni üzmüş olur.\" buyurmuştur.",
              "Tirmizî ve diğer kaynaklarda, Peygamberimizin onu \"cennet kadınlarının efendisi\" diye müjdelediği bildirilir. Hz. Fâtıma çok mütevazı, hayâlı ve cömertti; evinde bir şey bulunmadığı hâlde bile kapısına gelen yoksulu boş çevirmemeye çalışırdı.",
              "Peygamberimizin son hastalığında yanındaydı. Buhârî ve Müslim'deki rivayete göre babası ona kulağına bir şey fısıldamış, o önce ağlamış sonra gülmüştür. Sonradan bunun, babasının bu hastalıkta vefat edeceğini ve ailesinden kendisine ilk kavuşacak kişinin Fâtıma olacağını haber vermesi olduğunu açıkladı. Gerçekten de Peygamberimizin vefatından kısa süre sonra, yaklaşık altı ay içinde, yirmi sekiz yaşları civarında vefat etti. Medine'de Bakî Kabristanı'na defnedildiği kabul edilir.",
              "Hz. Fâtıma'nın ilim ve edeple yetişmiş bir hanım olduğu, çocuklarına da bu terbiyeyi verdiği bilinir. Hasan ile Hüseyin'in yetişmesinde onun payı büyüktür. Peygamberimiz, onların ve Hz. Ali'nin evine sık sık uğrar, ihtiyaçlarını sorardı. Sabahın erken saatlerinde kapılarına gelip namaza kalkmalarını hatırlattığı da rivayet edilir. Ehl-i Beyt'e duyulan sevgi, Müslümanlar arasında hep onun sade ve takvalı kişiliğiyle birlikte anılmıştır.",
              "Hz. Fâtıma'nın hayatı, peygamber kızı olmanın ayrıcalığına değil; sabra, kanaate ve ibadete dayalı sade bir hayata örnektir.",
          ],
          "ders": "Büyük soy, büyük makam değil; sade yaşamak, yardım etmek ve Allah'ı anmakla asıl değer kazanılır."},
         {"baslik": "Hz. Âişe bint Ebû Bekir", "tarih": "Doğum: hicretten yaklaşık 9 yıl önce; Vefat: H. 58 (Medine); 'Ümmü'l-Mü'minîn', 'es-Sıddîka'",
          "metin": [
              "Hz. Âişe, İslâm'ın ilk dönemlerinde doğmuş, Hz. Ebû Bekir'in kızıdır. Çocukluğundan beri Müslüman bir evde büyüdü. Hz. Hatice'nin vefatından sonra, hicretten önce Peygamberimizle nikâhlandı; zifaf ise Medine'de hicretin ikinci yılında gerçekleşti. Peygamberimizin hayatında en yakın tanık olan hanımlarından biri olarak, vahyin indiği evde yıllarca bulundu.",
              "Zekâsı, hafızası ve ilme düşkünlüğüyle öne çıktı. Peygamberimiz (s.a.v.) vefat ettiğinde yaklaşık on sekiz yaşındaydı; ondan sonra elli yılı aşkın süre insanlara öğretmenlik yaptı. Yaklaşık iki bin iki yüz hadis rivayet etti ve bu yönüyle en çok hadis rivayet eden sahâbîler arasında yer aldı. Tefsir, fıkıh, tıp ve edebiyat konularında bilgisi vardı. Tirmizî'de Ebû Mûsâ el-Eş'arî, sahâbîlerin bir hadis konusunda zorlandıklarında Âişe'ye sorup mutlaka bir bilgi bulduklarını söylemiştir. Sahâbîlerin bazı rivayetlerini düzeltmesi, hadislerin değerlendirilmesinde de örnek olmuştur.",
              "Hayatının en sıkıntılı olaylarından biri \"ifk\" hâdisesidir. Müreysî seferi dönüşünde kolyesini aramak için kafileden geri kalmış, sonra Safvân b. Muattal'ın devesiyle kafileye ulaşmıştı. Münafıklar bu olay üzerine iftira yaydı. Hz. Âişe bir ay boyunca üzüntü içinde bekledi; sonunda Nûr sûresinin 11-20. âyetleri inerek onun temiz olduğunu bildirdi. Aynı seferde kolyesi yüzünden su bulunamayınca teyemmüm âyeti de inmiştir.",
              "Peygamberimiz hasta olduğunda hanımlarından izin alarak son günlerini Hz. Âişe'nin odasında geçirdi. Buhârî'de anlatıldığına göre vefatı onun göğsü ile boynu arasında gerçekleşti ve Mescid-i Nebevî'ye bitişik odasına defnedildi. Daha sonra Hz. Ebû Bekir ve Hz. Ömer de aynı yere defnedildi.",
              "Peygamberimizin vefatından sonra Hz. Âişe, hilâfet dönemlerinde danışılan bir âlim oldu. Hz. Osman'ın şehit edilmesinin ardından çıkan karışıklık sırasında, kısasın alınması için Basra'ya giden gruba katıldı; Cemel Vakası'nda (H. 36) Hz. Ali ile karşı karşıya geldi. Sonradan bu olaydan dolayı pişmanlık duyduğu ve hatayı kabul ettiği rivayet edilir.",
              "Hz. Âişe'nin ilmi, ölümünden sonra da yaşadı. Öğrencileri arasında yeğeni Urve b. Zübeyr, Kâsım b. Muhammed ve Amre bint Abdurrahman gibi büyük âlimler vardı. Bu öğrenciler hadislerin ve fıkhın sonraki nesillere aktarılmasında büyük rol oynadı. Hz. Âişe aynı zamanda cömertliğiyle de tanınırdı; kendisine gelen malı, hesapsızca yoksullara dağıtırdı. Böylece ilim ve infak bir arada yürüyen bir hayat bıraktı.",
              "Ramazan ayında, hicretin 58. yılında Medine'de vefat etti; vasiyeti üzerine geceleyin Bakî Kabristanı'na defnedildi. Cenaze namazını Ebû Hureyre'nin kıldırdığı rivayet edilir.",
          ],
          "ders": "İlim, edep ve sabır bir arada olduğunda, büyük imtihanlar bile bir ümmete hizmet yoluna dönüşebilir."},
         {"baslik": "Hz. Ümmü Seleme", "tarih": "Vefat: yaklaşık H. 59-62 (Medine); 'Ümmü'l-Mü'minîn'",
          "metin": [
              "Hz. Ümmü Seleme'nin asıl adı Hind'dir. Mahzûmoğulları'ndan Ebû Ümeyye b. Muğîre'nin kızıdır. İlk olarak amcasının oğlu Ebû Seleme ile evlendi; ikisi de İslâm'a ilk girenler arasındaydı. Mekke'de müşriklerin eziyeti artınca Habeşistan'a hicret ettiler ve orada çocukları Seleme ile Zeyneb'i dünyaya getirdiler. Daha sonra Mekke'ye dönüp ardından Medine'ye hicret etmek istediler.",
              "Medine'ye hicret yolculuğu çok acı oldu. Rivayetlere göre Ümmü Seleme'nin ailesi onu eşinden ayırdı; Ebû Seleme'nin ailesi de oğullarını aldı. Bir yıl kadar her gün sabah Ebtah denen yerde oturup ağladı. Sonunda ailesi acıdı ve çocuğunu kendisine verdi. O da tek başına, çocuğuyla Medine'ye yola çıktı. Yolda Osman b. Talha ile karşılaştı; henüz Müslüman olmayan Osman, onu devesinin yanında yürüyerek Kuba'ya kadar götürdü. Ümmü Seleme sonradan onun gibi cömert bir adam görmediğini söylemiştir.",
              "Ebû Seleme Uhud'da aldığı bir yaradan dolayı hicretin dördüncü yılında vefat etti. Ümmü Seleme dört küçük çocukla yalnız kaldı. Müslim'deki rivayette Peygamberimizin \"Müslüman bir kimseye musibet geldiğinde 'İnnâ lillâhi ve innâ ileyhi râciûn. Allah'ım, musibetimde bana ecir ver ve bana daha hayırlısını ver' derse, Allah ona daha hayırlısını verir.\" buyurduğu anlatılır. Ümmü Seleme bu duayı okudu; \"Ebû Seleme'den daha hayırlısı kim olabilir?\" diye düşünse de sonunda Allah'ın Resûlü'yle evlendi. İddeti bittikten sonra Peygamberimiz onunla evlendi ve çocuklarına da babalık etti.",
              "Zekâsı ve isabetli görüşüyle tanınırdı. Hudeybiye'de müşriklerle yapılan anlaşma Müslümanları üzüntüye boğmuş, Peygamberimiz kurbanlarını kesip tıraş olmalarını emrettiğinde başlangıçta kimse harekete geçmemişti. Ümmü Seleme'nin tavsiyesi üzerine Peygamberimiz hiç konuşmadan kurbanını kesip tıraş oldu; bunu gören sahâbîler de hemen aynısını yaptı. Bu olay Buhârî'de geçer.",
              "Ümmü Seleme'nin Peygamberimizin hanımları arasında ayrı bir yeri vardı. Sakin ve olgun mizacıyla tanınır, kadınların dinî meselelerini Peygamberimize açıkça sorardı. Bu yüzden onun rivayetleri özellikle kadınlara ait hükümlerde önemli bir kaynak oldu. Yetim kalan çocuklarına bir anne olarak sahip çıkması, sonradan Peygamberimizin himayesinde onları yetiştirmesi, sabrın nasıl ödüllendirildiğinin güzel bir örneğidir.",
              "Peygamberimizin vefatından sonra uzun yıllar yaşadı; yaklaşık üç yüz seksen hadis rivayet etti ve fıkhî meselelerde kendisine başvurulan âlimlerdendi. Vefat tarihi hakkında rivayetler farklıdır; en yaygın görüşe göre H. 59 civarında, seksenli yaşlarında Medine'de vefat etmiş ve Bakî'ye defnedilmiştir.",
          ],
          "ders": "Musibet anında sabır ve tevekkül gösterenin kapısını Allah, umduğundan daha geniş bir hayra açar."},
         {"baslik": "Hz. Nesîbe bint Ka'b (Ümmü Umâre)", "tarih": "Vefat: H. 13 sonrası (Medine); 'Ensâr'ın kahraman hanımı'",
          "metin": [
              "Nesîbe bint Ka'b, Medine'de Hazrec kabilesinin Neccâroğulları kolundandır; kunyesi Ümmü Umâre'dir. Medine'ye İslâm'ın girmesinden hemen sonra Müslüman oldu. Hicretten önceki ikinci Akabe biatına eşi Gazye b. Amr ve oğullarıyla birlikte katıldı. Bu biatta bulunan yetmiş üç erkeğin yanında iki hanımdan biri olarak Peygamberimize bağlılık sözü verdi.",
              "Medine'de Müslüman kadınların ilim öğrenmelerine ve toplum hizmetine katılmalarına örnek oldu. Savaşlarda ordunun arkasında yaralılara bakar, su taşır ve gerektiğinde kılıç kuşanırdı. Hudeybiye ve Hayber seferlerinde de bulunduğu bildirilir.",
              "En ünlü olayı Uhud Savaşı'dır. Başlangıçta Müslümanlar üstün gelirken okçuların yerlerini bırakması üzerine savaşın seyri değişti; birçok sahâbî dağıldı ve Peygamberimizin etrafında küçük bir grup kaldı. İbn Sa'd ve diğer kaynaklarda anlatıldığına göre Ümmü Umâre bu sırada elinde kılıç ve kalkanla Peygamberimizin yanında durup ona gelen saldırıları savuşturdu. Peygamberimiz sonradan, \"Uhud'da sağıma soluma baktığımda onu hep benim için savaşırken görüyordum.\" buyurmuştur. Vücudunda on iki civarında yara aldığı, omzundaki derin yaranın uzun süre tedavi edildiği rivayet edilir.",
              "Peygamberimiz ona ve ailesine hayır dua etti. Rivayete göre Ümmü Umâre, Peygamberimizden cennette kendisine ve ailesine arkadaşlık etmeleri için dua etmesini istedi; Peygamberimiz de dua etti. O da, \"Artık dünyada başıma ne gelirse umurumda değil.\" dedi. Bu rivayet tarih kaynaklarında yer alır.",
              "Hz. Ebû Bekir döneminde ridde savaşlarında, Müseylime'ye karşı yapılan Yemâme Savaşı'na (H. 12) oğlu Abdullah ile birlikte katıldı. Bu savaştan önce diğer oğlu Habîb'in, Müseylime tarafından esir alınarak şehit edildiği rivayet edilir. Ümmü Umâre savaşta Müseylime'ye ulaşmak istedi, kolu kesildi ve yine bir hayli yara aldı; Müseylime'nin öldürülmesinde oğlu Abdullah'ın da payı olduğu bildirilir. Hz. Ebû Bekir kendisini ziyaret edip hâlini sorar, çok değer verirdi.",
              "Uhud'daki cesareti, İslâm tarihinde kadınların yalnız ev işleriyle sınırlı kalmadığını, gerektiğinde ümmetin savunmasına da omuz verebildiğini gösterir. Elbette burada kastedilen, zor bir dönemde sadakat ve cesaret göstermektir. Ümmü Umâre'nin hayatı, bağlılığın söz değil, çoluk çocuğuyla birlikte yaşanan fedakârlık olduğunu gösterir. Müslüman hanımlar arasında adı, Ensâr'ın bu konudaki en güçlü örneklerinden biri olarak anılır.",
              "Vefat yılı kesin bilinmez; Yemâme'den sonra Medine'de vefat ettiği kabul edilir. Ümmü Umâre, hanımların da dinin korunmasında fedakârca görev alabildiğinin canlı bir örneği olarak anılır.",
          ],
          "ders": "Hak uğruna cesaret yalnız erkeklere özgü değildir; samimi bir iman hem kadını hem erkeği savunmaya taşır."},
         {"baslik": "Hz. Hansâ bint Amr", "tarih": "Vefat: yaklaşık H. 24 (rivayete göre); Câhiliye ve sadru'l-İslâm şairesi",
          "metin": [
              "Hansâ, asıl adıyla Tümâdır bint Amr, Süleym kabilesindendir. \"Hansâ\" (ceylan burunlu) lakabıyla anılır. Câhiliye döneminde Arap şiirinin en güçlü kadın şairlerindendir. Özellikle ağıt türündeki şiirleriyle ünlenmiştir. Kardeşleri Muâviye ile Sahr bir kabile savaşında öldürülünce onlar için yazdığı ağıtlar, Arap edebiyatında çok ünlü oldu; özellikle Sahr'a duyduğu derin üzüntüyle tanınır.",
              "Hicretin dokuzuncu yılı civarında, Süleym kabilesinden bir heyetle birlikte Medine'ye gelip Peygamberimizin huzurunda Müslüman oldu. Kaynaklarda Peygamberimizin onun şiirlerini dinlemekten hoşlandığı ve \"Devam et, ey Hansâ!\" diyerek teşvik ettiği rivayet edilir. Bu, İslâm'ın güzel sözü ve edebiyatı reddetmediğini, onu hakka yönelttiğini gösterir.",
              "Müslüman olduktan sonra şiirlerinin konusu ve tavrı değişti. Câhiliye döneminde kardeşleri için yas tutarken sert bir isyan ve ağlama hâli vardı; İslâm'dan sonra ise kaderi kabullenme ve Allah'a teslimiyet duygusu öne çıktı. Böylece ölüm karşısında sabrı ve imanı yansıtan bir örnek hâline geldi.",
              "En ünlü olayı Kadisiye Savaşı'dır (H. 14 civarı). Rivayete göre Hansâ dört oğlunu savaşa götürdü ve onlara sabırla savaşmalarını, kaçmamalarını öğütledi. Sabah olduğunda oğulları savaşa girdi ve hepsi şehit düştü. Haberi aldığında, \"Beni onların şehadetiyle şereflendiren Allah'a hamd olsun; umarım ki beni onların yanına, rahmetinin gölgesinde toplar.\" dediği anlatılır. Bu anlatım kaynaklarda yaygındır, ancak ayrıntıları rivayet niteliğindedir.",
              "Hz. Ömer, onun bu fedakârlığı üzerine devlet hazinesinden her ay oğullarının hakkını ona vermeye devam etti. Hansâ'nın vefat tarihi tam bilinmemekle birlikte, Hz. Osman döneminin başlarında, vefat ettiği rivayet edilir.",
              "Hansâ'nın şiirleri ve ağıtları, Arap edebiyatında uzun yıllar okunmuş, ona ait bir divan günümüze ulaşmıştır. Onun hayatı, İslâm'ın bir insanın yeteneğini yok etmediğini, onu iyi bir yöne çevirdiğini gösterir. Kadisiye'deki tavrı da sabırla birleşen edebî duyarlılığın, imanla nasıl şekillendiğini ortaya koyar. Edebiyatta olduğu gibi imanda da güçlü kadınların izleri, İslâm tarihi boyunca sürmüştür.",
              "Hansâ, edebiyat yeteneğini İslâm'dan sonra da değerlendirmiş, kaybın acısı karşısında sabrı tercih etmiş ve evlatlarını Allah yolunda yetiştirmiş bir anne olarak hatırlanır.",
          ],
          "ders": "Acı karşısında isyan yerine sabır ve şükür, imanın en güzel meyvesidir."},
         {"baslik": "Hz. Enes b. Mâlik", "tarih": "Doğum: hicretten yaklaşık 10 yıl önce; Vefat: H. 91-93 (Basra); 'Hâdimü Resûlillâh'",
          "metin": [
              "Enes b. Mâlik, Medineli Hazrec kabilesinin Neccâroğulları kolundandır. Annesi, sahâbî hanım Ümmü Süleym'dir. Peygamberimiz Medine'ye hicret ettiğinde Enes yaklaşık on yaşındaydı. Annesi onu Peygamberimize götürdü ve \"Ey Allah'ın Resûlü, Enes senin hizmetinde olsun.\" diyerek teslim etti. Böylece Enes, on yıl boyunca Peygamberimizin yanında, onun evinde ve seferlerinde hizmet etti.",
              "Enes, bu uzun hizmeti süresince Peygamberimizin ahlâkını en yakından gören kişilerden biri oldu. Buhârî ve Müslim'de aktardığına göre Enes şöyle demiştir: \"On yıl Peygamberimize hizmet ettim; bana hiç 'öf' demedi, yaptığım bir iş için 'Neden yaptın?' ya da yapmadığım bir iş için 'Neden yapmadın?' demedi.\" Bu söz, Peygamberimizin çocuklara ve hizmetçilere gösterdiği şefkati ortaya koyar.",
              "Annesi Ümmü Süleym, Peygamberimizden Enes için dua etmesini istedi. Peygamberimiz, \"Allah'ım, onun malını ve çocuklarını çoğalt, ömrünü uzat ve verdiğin rızkı bereketli kıl.\" diye dua etti. Enes, bu duanın tecelli ettiğini; malının, evlatlarının ve ömrünün bereketli olduğunu anlatır. Çocuk ve torunlarının sayısının yüzü aştığı rivayet edilir.",
              "Peygamberimizin vefatından sonra Medine'de kalıp hadis rivayet etti. Hz. Ebû Bekir zamanında Bahreyn'e zekât memuru olarak gönderildi. Sonraki yıllarda Basra'ya yerleşti ve burada ilim öğretmeye devam etti. En çok hadis rivayet eden sahâbîlerdendir; rivayet ettiği hadislerin sayısı bin ikiyüzden fazladır ve Buhârî ile Müslim'de çok sayıda hadisi yer alır. Özellikle Peygamberimizin günlük hayatını, ibadetini ve ahlâkını anlatan rivayetleri çok değerlidir.",
              "Çok uzun yaşadı. Basra'da vefat eden son sahâbîlerden biridir; vefat yılı hicretin 91 ile 93'ü arasında verilir ve yaşının yüz civarında olduğu söylenir. Peygamberimize ait bazı eşyalarını, saçından bir parça ve nalınını saklayıp teberrük olarak muhafaza ettiği rivayet edilir.",
              "Enes'in aktardığı hadisler, Peygamberimizin sofrasından yürüyüşüne, mizahından çocuklarla ilişkisine kadar günlük hayatın ayrıntılarını bize ulaştırır. Örneğin Peygamberimizin çocuklara selâm verdiğini ve Medine'de küçüklere \"Ey oğulcuğum\" diye hitap ettiğini bize o anlatır. Bu bilgiler, Peygamberimizin ahlâkını sadece inanç olarak değil, gündelik bir hayat örneği olarak okumamızı sağlar.",
              "Enes b. Mâlik, çocuk yaşta Peygamberimizin yanında yetişmenin ve onun ahlâkından nasibini almanın en güzel örneklerinden biridir.",
          ],
          "ders": "Güzel ahlâk, bir gençle kurulan sabırlı ve şefkatli ilişkinin yıllar sonra bile anlatılan en büyük derstir."},
         {"baslik": "Hz. Üsâme b. Zeyd", "tarih": "Doğum: hicretten yaklaşık 7 yıl önce; Vefat: yaklaşık H. 54 (Medine); 'el-Hibb İbnü'l-Hibb'",
          "metin": [
              "Üsâme, Peygamberimizin âzatlı kölesi ve evlatlığı Zeyd b. Hârise ile Peygamberimizin dadısı Ümmü Eymen'in oğludur. Mekke'de, İslâm'ın ilk yıllarında doğdu ve Müslüman bir evde büyüdü. Babası gibi Peygamberimizin çok sevdiği biriydi; bu yüzden \"el-Hibb İbnü'l-Hibb\" (sevilen kişinin sevilen oğlu) diye anılırdı.",
              "Peygamberimiz onu çocukken kucağına alır, bir dizine onu, diğer dizine torunu Hz. Hasan'ı oturtup \"Allah'ım, ben bunları seviyorum, sen de sev.\" diye dua ederdi; bu hadis Buhârî'de geçer. Üsâme Medine'de Peygamberimizin yakınında yetişti. Uhud ve Hendek'te yaşının küçük olması sebebiyle savaşa alınmadı; sonraki seferlerde, özellikle Hayber ve Hunayn'da bulundu.",
              "Hicretin sekizinci yılında Mûte Savaşı'nda babası Zeyd şehit düştü. Peygamberimiz daha sonra onu gençliğine rağmen önemli görevlere getirdi. Çok genç yaşta, yaklaşık on sekiz-yirmi yaşlarında iken Bizans sınırına gidecek orduya komutan tayin edildi. Bazıları genç yaşta komutan olmasını eleştirince Peygamberimiz minbere çıkıp, \"Onun komutanlığına itiraz ediyorsunuz; daha önce babasının komutanlığına da itiraz etmiştiniz. Allah'a yemin olsun ki babası da komutanlığa layıktı; Üsâme de insanların bana en sevgili olanlarındandır.\" buyurdu (Buhârî).",
              "Ordu hazırlanırken Peygamberimiz hastalandı ve vefat etti. Hz. Ebû Bekir hilâfete geçtiğinde, Peygamberimizin gönderdiği ordunun geri çevrilmeyeceğini söyleyerek Üsâme'nin komutasındaki orduyu yola çıkardı. Ordu görevini tamamlayıp ganimetle Medine'ye döndü. Hz. Ömer de ona büyük saygı gösterdi ve maaşını yüksek tuttu.",
              "Üsâme'nin hayatında unutulmayan bir ders de bir savaş sırasında yaşadı. Düşman saflarından bir kişi, Üsâme'nin kılıcı üzerine kalkınca \"Lâ ilâhe illallah\" dedi; Üsâme onu yine de öldürdü. Peygamberimiz bunu duyunca ona, \"Onun kelime-i tevhîd söylemesine rağmen mi öldürdün?\" diye üzüntüyle sordu; Üsâme can korkusuyla söylediğini sandığını anlattı, Peygamberimiz, \"Kalbini yarıp baktın mı?\" dedi ve bu sözü o kadar tekrar etti ki Üsâme, o güne kadar Müslüman olmamış olmayı temenni ettiğini söyledi (Buhârî, Müslim).",
              "Üsâme'nin hayatı, Peygamberimizin gençlere güvenmesinin ve liyakatı yaşa değil, güvene ve yeteneğe göre değerlendirmesinin örneğidir. Köle çocuğu olarak doğmuş biri, İslâm toplumunda orduya komuta edebilecek bir yere gelmiştir. Bu, İslâm'ın doğuştan gelen sınıf ayrımlarını ortadan kaldırdığını ve insanı takvası ve çalışmasıyla değerlendirdiğini gösterir.",
              "Hz. Ali ile Hz. Muâviye arasındaki fitne döneminde taraf olmayıp kenarda kaldı. Hicretin yaklaşık 54. yılında Medine'de vefat ettiği rivayet edilir.",
          ],
          "ders": "Genç yaşta emanet edilen görev ve kelime-i tevhîd söyleyenin canına saygı, bir mümini yetiştiren iki büyük derstir."},
     ]},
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
    67: "Mülk (Tebâreke)", 78: "Nebe", 56: "Vâkıa", 62: "Cuma",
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
<meta charset="utf-8">
<style>
:root{color-scheme:light dark;--g:#1b7f5a;--a:#b8963e;--f:#1d2a24;--m:#6b7a72;--c:#ffffff;--l:rgba(27,127,90,.25)}
@media (prefers-color-scheme:dark){:root{--f:#eef3ef;--m:#9fb0a6;--c:#17221d;--l:rgba(120,200,160,.28)}}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--f);background:transparent}
.pl{border:1px solid var(--l);border-radius:20px;padding:14px 14px 12px;background:linear-gradient(165deg,rgba(27,127,90,.12),rgba(184,150,62,.12)),var(--c);box-shadow:0 4px 14px rgba(0,0,0,.08)}
.top{display:flex;align-items:center;justify-content:space-between;gap:8px}
#lbl{font-weight:800;font-size:1.02rem;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#cnt{font-size:.78rem;font-weight:700;color:var(--a);white-space:nowrap}
.bar{height:5px;border-radius:5px;background:var(--l);margin:10px 0 2px;overflow:hidden}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--g),var(--a));border-radius:5px;transition:width .3s}
.sk{display:flex;align-items:center;gap:8px;margin-top:10px;font-size:.74rem;color:var(--m);font-variant-numeric:tabular-nums}
input[type=range]{flex:1;min-width:0;height:22px;-webkit-appearance:none;appearance:none;background:transparent;margin:0}
input[type=range]::-webkit-slider-runnable-track{height:5px;border-radius:5px;background:linear-gradient(90deg,var(--g) var(--p,0%),var(--l) var(--p,0%))}
input[type=range]::-moz-range-track{height:5px;border-radius:5px;background:var(--l)}
input[type=range]::-moz-range-progress{height:5px;border-radius:5px;background:var(--g)}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:16px;height:16px;border-radius:50%;background:var(--g);border:2px solid #fff;margin-top:-5.5px;box-shadow:0 1px 4px rgba(0,0,0,.35)}
input[type=range]::-moz-range-thumb{width:14px;height:14px;border-radius:50%;background:var(--g);border:2px solid #fff}
.ct{display:flex;align-items:center;justify-content:center;gap:14px;margin-top:8px}
button{font:inherit;cursor:pointer;border:0;color:inherit;-webkit-tap-highlight-color:transparent}
.ic{width:44px;height:44px;border-radius:50%;background:rgba(128,128,128,.14);display:grid;place-items:center;font-size:1.05rem;transition:transform .08s,background .15s}
.ic:active{transform:scale(.92)}.ic:disabled{opacity:.35}
.pp{width:60px;height:60px;border-radius:50%;background:linear-gradient(145deg,var(--g),#14634a);color:#fff;font-size:1.5rem;display:grid;place-items:center;box-shadow:0 5px 14px rgba(27,127,90,.45);transition:transform .08s}
.pp:active{transform:scale(.94)}
.op{display:flex;justify-content:center;gap:8px;margin-top:10px}
.ch{padding:6px 12px;border-radius:999px;font-size:.8rem;font-weight:700;background:rgba(128,128,128,.14)}
.ch.on{background:var(--a);color:#fff}
button:focus-visible{outline:2px solid var(--a);outline-offset:2px}
</style>
<div class="pl">
  <div class="top"><div id="lbl"></div><div id="cnt"></div></div>
  <div class="bar"><i id="ov"></i></div>
  <div class="sk"><span id="t0">0:00</span><input id="sk" type="range" min="0" max="1000" value="0" aria-label="Ayet içinde konum"><span id="t1">0:00</span></div>
  <div class="ct">
    <button class="ic" id="p" aria-label="Önceki ayet"><svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M6 6h2v12H6zM9.5 12 18 6v12z"/></svg></button>
    <button class="pp" id="pp" aria-label="Oynat"></button>
    <button class="ic" id="n" aria-label="Sonraki ayet"><svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M16 6h2v12h-2zM6 18V6l8.5 6z"/></svg></button>
  </div>
  <div class="op"><button class="ch" id="sp">1x</button><button class="ch" id="lp">↻ Ayeti tekrarla</button></div>
</div>
<audio id="a" preload="auto"></audio>
<script>
const D=__DATA__;let i=D.b,rp=0,hz=[0.75,1,1.25,1.5],hi=1,ol=false;
const $=id=>document.getElementById(id),a=$('a');const PL='<svg viewBox="0 0 24 24" width="28" height="28" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>',PA='<svg viewBox="0 0 24 24" width="28" height="28" fill="currentColor"><path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/></svg>';
const pre=[new Audio(),new Audio()];pre.forEach(p=>{p.preload='auto'});
function hazirla(){for(let k=1;k<=2;k++){const u=D.u[i+k];if(u&&pre[k-1].dataset.u!==u){pre[k-1].dataset.u=u;pre[k-1].src=u;try{pre[k-1].load();}catch(e){}}}}
function rate(){a.defaultPlaybackRate=hz[hi];a.playbackRate=hz[hi];}
function sn(t){if(!isFinite(t))return'0:00';t=Math.floor(t);return Math.floor(t/60)+':'+String(t%60).padStart(2,'0');}
function ui(){$('lbl').textContent=D.l[i];$('cnt').textContent=(i+1)+' / '+D.u.length;$('ov').style.width=(100*(i+1)/D.u.length)+'%';$('p').disabled=i<=0;$('n').disabled=i>=D.u.length-1;$('pp').innerHTML=a.paused?PL:PA;$('pp').setAttribute('aria-label',a.paused?'Oynat':'Duraklat');}
function show(auto){a.src=D.u[i];$('sk').value=0;$('sk').style.setProperty('--p','0%');$('t0').textContent='0:00';$('t1').textContent='0:00';rate();ui();if(auto){const p=a.play();if(p&&p.catch)p.catch(()=>{});}hazirla();}
a.onended=()=>{if(ol){a.currentTime=0;a.play().catch(()=>{});return;}if(i<D.u.length-1){i++;show(true);}else ui();};
a.onerror=()=>{if(a.src&&i<D.u.length-1){setTimeout(()=>{i++;show(true);},400);}};
a.onplay=()=>{rate();ui();};a.onpause=ui;a.onplaying=hazirla;
a.ontimeupdate=()=>{if(a.duration){const v=1000*a.currentTime/a.duration;$('sk').value=v;$('sk').style.setProperty('--p',(v/10)+'%');$('t0').textContent=sn(a.currentTime);}};
a.onloadedmetadata=()=>{$('t1').textContent=sn(a.duration);rate();};
$('sk').oninput=e=>{if(a.duration){a.currentTime=a.duration*e.target.value/1000;e.target.style.setProperty('--p',(e.target.value/10)+'%');}};
$('pp').onclick=()=>{if(a.paused){const p=a.play();if(p&&p.catch)p.catch(()=>{});}else a.pause();};
$('p').onclick=()=>{if(a.currentTime>3){a.currentTime=0;return;}if(i>0){i--;show(!a.paused||true);}};
$('n').onclick=()=>{if(i<D.u.length-1){i++;show(true);}};
$('sp').onclick=()=>{hi=(hi+1)%hz.length;$('sp').textContent=hz[hi]+'x';rate();};
$('lp').onclick=()=>{ol=!ol;$('lp').classList.toggle('on',ol);};
$('sp').classList.add('on');
show(false);
</script>
"""


def oynatici(urls, etiketler, bas=0):
    """Ayet seslerini sırayla çalan basit oynatıcı."""
    import streamlit.components.v1 as components

    veri = json.dumps({"u": urls, "l": etiketler, "b": bas}, ensure_ascii=False).replace("</", "<\\/")
    components.html(_OYNATICI.replace("__DATA__", veri), height=225)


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
    aktivite_kaydet("elifba", poz)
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
    aktivite_kaydet("kuran", f"{no}:{sf}")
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
        aktivite_kaydet("dua", ac)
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
    aktivite_kaydet("sure", no)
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
[data-testid="stHorizontalBlock"]:has([class*="st-key-tbs_"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.5rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-tbs_"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-tbs_"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-tbopen-"],[class*="st-key-tbdone-"]{border:1px solid rgba(184,150,62,.45)!important;border-radius:22px!important;padding:.9rem .9rem .8rem!important;margin-bottom:.7rem;background:linear-gradient(165deg,rgba(43,112,201,.08),rgba(184,150,62,.10))!important;box-shadow:0 3px 12px rgba(0,0,0,.06)}
[class*="st-key-tbdone-"]{border-color:rgba(27,127,90,.6)!important;background:linear-gradient(165deg,rgba(27,127,90,.14),rgba(27,127,90,.05))!important}
.tb-ust{display:flex;align-items:center;gap:.9rem;padding:.8rem 1rem;border-radius:22px;border:1px solid rgba(43,112,201,.35);background:linear-gradient(135deg,rgba(43,112,201,.14),rgba(184,150,62,.12));margin:.3rem 0 .8rem}
.tb-halka{flex:0 0 auto;width:62px;height:62px;border-radius:50%;display:grid;place-content:center;text-align:center;background:radial-gradient(closest-side,var(--background-color,Canvas) 76%,transparent 78%),conic-gradient(#2b70c9 var(--o),rgba(128,128,128,.25) 0)}
.tb-halka b{font-size:1.2rem;line-height:1}.tb-halka small{font-size:.62rem;opacity:.7}
.tb-bas{font-weight:800;font-size:1.02rem}.tb-alt{font-size:.82rem;opacity:.75;margin-top:2px}
.tb-h{display:flex;align-items:center;gap:.6rem}
.tb-n{flex:0 0 auto;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:.88rem;background:#2b70c9;color:#fff}
.tb-t{flex:1;min-width:0;font-weight:800;line-height:1.25}
.tb-p{flex:0 0 auto;padding:.15rem .6rem;border-radius:999px;background:#b8963e;color:#fff;font-weight:800;font-size:.82rem}
[class*="st-key-tbdone-"] .tb-n{background:#1b7f5a}
.tb-ar{font-size:1.75rem;text-align:center;margin:.7rem 0 .4rem;padding:.6rem .5rem;border-radius:16px;background:rgba(128,128,128,.10);line-height:2.1}
.tb-ok{font-style:italic;text-align:center;font-size:.95rem;margin:.2rem 0 .35rem}
.tb-an{text-align:center;font-size:.88rem;opacity:.8;margin-bottom:.35rem}
.tb-not{font-size:.8rem;opacity:.7;text-align:center;margin-bottom:.35rem}
.tb-bar{height:6px;border-radius:6px;background:rgba(128,128,128,.22);margin:.5rem 0 .2rem;overflow:hidden}
.tb-bar i{display:block;height:100%;background:linear-gradient(90deg,#2b70c9,#b8963e);border-radius:6px}
.sy-sf{border:1px solid rgba(184,150,62,.5);border-radius:22px;padding:1.2rem 1.1rem 1rem;margin:.4rem 0 .8rem;background:linear-gradient(180deg,rgba(184,150,62,.12),rgba(128,128,128,.04));box-shadow:0 3px 14px rgba(0,0,0,.07)}
.sy-no{font-size:.78rem;font-weight:800;letter-spacing:.08em;color:#b8963e;text-transform:uppercase}
.sy-bas{font-size:1.5rem;font-weight:800;line-height:1.25;margin:.2rem 0 .45rem}
.sy-tar{display:inline-block;padding:.1rem .65rem;border-radius:999px;background:rgba(27,127,90,.16);font-size:.8rem;font-weight:700;margin-bottom:.4rem}
.sy-p{font-family:Georgia,"Times New Roman",serif;font-size:1.06rem;line-height:1.75;margin:0;text-indent:1.5em;text-align:justify;text-justify:inter-word;hyphens:auto;-webkit-hyphens:auto;word-spacing:-.02em}
.sy-p.ilk{text-indent:0}
.sy-pn{text-align:center;font-family:Georgia,serif;font-size:.85rem;opacity:.65;margin-top:1rem;letter-spacing:.2em}
.sy-p.ilk::first-letter{font-size:2.6rem;font-weight:800;float:left;line-height:1;margin:.12rem .4rem 0 0;color:#1b7f5a}
.sy-ders{margin-top:1rem;padding:.7rem .9rem;border-radius:14px;background:rgba(27,127,90,.12);border-left:4px solid #1b7f5a;font-size:.95rem;line-height:1.55}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_syk"]){flex-direction:row!important;flex-wrap:nowrap!important;gap:.6rem!important}
[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_syk"])>[data-testid="stColumn"],[data-testid="stHorizontalBlock"]:has([class*="st-key-kart_syk"])>[data-testid="column"]{min-width:0!important;width:auto!important;flex:1 1 0!important}
[class*="st-key-kart_syk"]{--c:#b8963e;padding:.9rem .6rem!important;border:1px solid rgba(184,150,62,.5)!important;border-radius:20px!important;background:linear-gradient(165deg,rgba(27,127,90,.12),rgba(184,150,62,.14))!important;margin-bottom:.4rem}
.sy-kp{text-align:center}.sy-ke{font-size:2.4rem;line-height:1.1}.sy-kt{font-weight:800;font-size:1.05rem;margin:.2rem 0}.sy-ka{font-size:.78rem;opacity:.75}
.sy-kb{height:6px;border-radius:6px;background:rgba(128,128,128,.25);margin:.5rem .3rem .25rem;overflow:hidden}.sy-kb i{display:block;height:100%;background:linear-gradient(90deg,#1b7f5a,#b8963e)}
.pf-ust{display:flex;align-items:center;gap:.9rem;padding:.9rem 1rem;border-radius:22px;border:1px solid rgba(124,58,237,.35);background:linear-gradient(135deg,rgba(124,58,237,.14),rgba(184,150,62,.12));margin:.3rem 0 .6rem}
.pf-av{flex:0 0 auto;width:62px;height:62px;border-radius:50%;display:grid;place-items:center;font-size:2rem;background:rgba(128,128,128,.18)}
.pf-ad{font-weight:800;font-size:1.2rem}.pf-alt{font-size:.85rem;opacity:.8;margin-top:2px}
.pf-bas{font-weight:800;margin:.8rem 0 .4rem}
.pf-g{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.5rem}
.pf-k{display:flex;flex-direction:column;align-items:center;padding:.6rem .3rem;border-radius:16px;border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);text-align:center}
.pf-k span{font-size:1.3rem}.pf-k b{font-size:1.4rem;line-height:1.2}.pf-k small{font-size:.74rem;opacity:.75}
.pf-gr{display:flex;align-items:flex-end;gap:.35rem;height:150px;padding:1.2rem .3rem .2rem;border-radius:16px;border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.05)}
.pf-c{flex:1 1 0;min-width:0;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:2px;position:relative}
.pf-c i{display:block;width:100%;max-width:34px;border-radius:7px 7px 3px 3px;background:linear-gradient(180deg,#2b70c9,#7c3aed);opacity:.75}
.pf-c.son i{background:linear-gradient(180deg,#b8963e,#1b7f5a);opacity:1}
.pf-c em{font-style:normal;font-size:.68rem;font-weight:700}.pf-c span{font-size:.66rem;opacity:.75;white-space:nowrap}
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


def _tb_say(i, adet):
    k = f"tbc_{i}"
    st.session_state[k] = min(st.session_state.get(k, 0) + 1, adet)


def _tb_ayar(i, deger):
    st.session_state[f"tbc_{i}"] = deger


def render_tesbihat():
    st.title("🧎 Namaz Tesbihatı")
    st.caption("Farz namazlardan sonra yaygın olarak okunan sıra. Okunuşlar yaklaşık yazılmıştır.")
    ss = st.session_state
    if ss.get("tbc_gun") != today():  # her takvim günü işaretler sıfırlanır
        for k in [k for k in ss if str(k).startswith("tbc_")]:
            del ss[k]
        ss["tbc_gun"] = today()
    adimlar = d.TESBIHAT
    yapildi = [ss.get(f"tbc_{i}", 0) >= a["adet"] for i, a in enumerate(adimlar)]
    n = sum(yapildi)
    for i, y in enumerate(yapildi):
        if y:
            aktivite_kaydet("tesbihat", i)
    st.markdown(
        f'<div class="tb-ust"><div class="tb-halka" style="--o:{round(100 * n / len(adimlar))}%"><b>{n}</b><small>/ {len(adimlar)}</small></div>'
        f'<div><div class="tb-bas">{"Tesbihat tamam, Allah kabul etsin 🤲" if n == len(adimlar) else "Namaz sonrası adımlar"}</div>'
        f'<div class="tb-alt">Her adımı okuyunca işaretle. 33 defalık adımlarda her okuyuşta dokun.</div></div></div>',
        unsafe_allow_html=True)
    for i, a in enumerate(adimlar):
        adet = a["adet"]
        c = min(ss.get(f"tbc_{i}", 0), adet)
        bitti = yapildi[i]
        with st.container(key=f"{'tbdone' if bitti else 'tbopen'}-{i}"):
            pill = f'<span class="tb-p">{adet}×</span>' if adet > 1 else ""
            tik = "✓" if bitti else str(i + 1)
            html = f'<div class="tb-h"><span class="tb-n">{tik}</span><div class="tb-t">{a["ad"]}</div>{pill}</div>'
            if a["ar"]:
                html += (f'<div class="ar tb-ar">{a["ar"]}</div><div class="tb-ok">{a["ok"]}</div>'
                         f'<div class="tb-an">{a["an"]}</div>')
            if a["not"]:
                html += f'<div class="tb-not">{a["not"]}</div>'
            if adet > 1:
                html += f'<div class="tb-bar"><i style="width:{round(100 * c / adet)}%"></i></div>'
            st.markdown(html, unsafe_allow_html=True)
            if adet > 1:
                b1, b2 = st.columns([4, 1])
                b1.button("✓ Tamamlandı" if bitti else f"＋1   ·   {c} / {adet}", key=f"tbs_{i}", on_click=_tb_say, args=(i, adet),
                          disabled=bitti, type="secondary" if bitti else "primary", use_container_width=True)
                b2.button("↺", key=f"tbr_{i}", on_click=_tb_ayar, args=(i, 0), help="Sıfırla", use_container_width=True)
            else:
                st.button("↺ Geri al" if bitti else "✓ Okudum", key=f"tbs_{i}", on_click=_tb_ayar, args=(i, 0 if bitti else 1),
                          type="secondary" if bitti else "primary", use_container_width=True)
    st.caption("Sayaç sayfa kapanınca sıfırlanır. Uzun zikirler için Günlük Zikir bölümündeki zikirmatiği kullanabilirsiniz.")


def _kissa_ac(kid):
    st.session_state["kissa_ac"] = kid


KITAP_MODULLERI = {
    "siyer": ("SIYER", "siyer_ilerleme", "🕌 Peygamberimizin Hayatı"),
    "sahabe": ("SAHABE", "sahabe_ilerleme", "🌟 Hayâtü's-Sahâbe"),
}


def _kitaplar(m):
    return {k["id"]: k for k in globals()[KITAP_MODULLERI[m][0]]}


def _sy_kaydet(m, kitap, sf):
    anahtar = KITAP_MODULLERI[m][1]
    il = get_prog(anahtar, {})
    il[kitap] = sf
    il[kitap + "_maks"] = max(int(il.get(kitap + "_maks", 0)), sf + 1)
    il["son"] = kitap
    il.setdefault("okunan", [])
    if kitap + ":" + str(sf) not in il["okunan"]:
        il["okunan"].append(kitap + ":" + str(sf))
    set_prog(anahtar, il)


def _sy_ac(m, kitap, sf=None):
    ss = st.session_state
    ss[m + "_kitap"] = kitap
    if kitap:
        if sf is None:
            sf = int(get_prog(KITAP_MODULLERI[m][1], {}).get(kitap, 0))
        ss[m + "_sf"] = sf
        _sy_kaydet(m, kitap, sf)


def _sy_git(m, kitap, fark, n):
    sf = min(max(st.session_state.get(m + "_sf", 0) + fark, 0), n - 1)
    st.session_state[m + "_sf"] = sf
    _sy_kaydet(m, kitap, sf)


def _kitap_oku(m):
    import html as _h
    _, anahtar, baslik = KITAP_MODULLERI[m]
    st.title(baslik)
    ss = st.session_state
    kitaplar = _kitaplar(m)
    il = get_prog(anahtar, {})
    kid = ss.get(m + "_kitap")
    if kid in kitaplar:
        kt = kitaplar[kid]
        n = len(kt["sayfalar"])
        sf = min(max(int(ss.get(m + "_sf", 0)), 0), n - 1)
        p = kt["sayfalar"][sf]
        aktivite_kaydet(m, f"{kid}:{sf}")
        st.button("📚 Menü" if m == "sahabe" else "📚 Kitap listesi", key=f"{m}_kitaplar", on_click=_sy_ac, args=(m, None))
        sh = m == "sahabe"
        if not sh:
            st.progress((sf + 1) / n, text=f"{kt['ad']} · Sayfa {sf + 1} / {n}")
        html = f'<div class="sy-sf" lang="tr"><div class="sy-no">{_h.escape(kt["ad"]) if sh else _h.escape(kt["ad"]) + f" · {sf + 1}. sayfa"}</div><div class="sy-bas">{_h.escape(p["baslik"])}</div>'
        if p.get("tarih"):
            html += f'<span class="sy-tar">{_h.escape(p["tarih"])}</span>'
        for i, mt in enumerate(p["metin"]):
            html += f'<div class="sy-p{" ilk" if i == 0 else ""}">{_h.escape(mt)}</div>'
        if p.get("ders"):
            html += f'<div class="sy-ders"><b>Bu sayfadan:</b> {_h.escape(p["ders"])}</div>'
        if not sh:
            html += f'<div class="sy-pn">— {sf + 1} —</div>'
        st.markdown(html + "</div>", unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        if m == "sahabe":
            c1.empty(); c2.empty()
        else:
          c1.button("◀ Önceki sayfa", key=f"cz_{m}_onc", on_click=_sy_git, args=(m, kid, -1, n), disabled=sf == 0, use_container_width=True)
          c2.button("Sonraki sayfa ▶", key=f"cz_{m}_snr", on_click=_sy_git, args=(m, kid, 1, n), disabled=sf == n - 1, use_container_width=True)
        if sf == n - 1 and m != "sahabe":
            st.success(f"{kt['ad']} kitabını bitirdiniz. Allah razı olsun.")
            if m == "siyer" and kid == "mekke":
                st.button("🌴 Medine Hayatı kitabına geç", key="sy_diger", on_click=_sy_ac, args=(m, "medine", 0), use_container_width=True)
        return
    son = il.get("son")
    if m == "sahabe":
        kt = kitaplar["sahabe"]
        st.caption("Bir sahâbî seçin. Sayfanın altında önceki ve sonraki sayfa düğmeleri vardır; kaldığınız yer kaydedilir.")
        if son in kitaplar:
            sf = min(int(il.get(son, 0)), len(kt["sayfalar"]) - 1)
            st.button(f"▶ Kaldığın yerden devam et: {kt['sayfalar'][sf]['baslik']}", key="sahabe_devam", on_click=_sy_ac, args=(m, son, sf), use_container_width=True, type="primary")
        okunan = set(il.get("okunan", []))
        sayfalar = kt["sayfalar"]
        for r in range(0, len(sayfalar), 2):
            with st.container(key=f"srrow_sh{r}"):
                for kol, i in zip(st.columns(2), range(r, min(r + 2, len(sayfalar)))):
                    p = sayfalar[i]
                    with kol, st.container(key=f"kart_sr_sh{i}"):
                        tik = " ✓" if f"sahabe:{i}" in okunan else ""
                        st.markdown(
                            f'<div class="dk-k"><div class="sr-ar" style="margin-top:.2rem">🌟</div>'
                            f'<div class="es-ok-ad">{_h.escape(p["baslik"])}{tik}</div><div class="es-an">{_h.escape(p.get("tarih", ""))}</div></div>',
                            unsafe_allow_html=True)
                        st.button("Aç", key=f"git_sr_sh{i}", on_click=_sy_ac, args=(m, "sahabe", i))
        return
    st.caption("İki kitap: Mekke ve Medine hayatı. Her sayfanın altında önceki ve sonraki sayfa düğmeleri vardır; kaldığınız yer kaydedilir.")
    if son in kitaplar:
        kt = kitaplar[son]
        sf = min(int(il.get(son, 0)), len(kt["sayfalar"]) - 1)
        st.button(f"▶ Kaldığın yerden devam et: {kt['ad']}, {sf + 1}. sayfa ({kt['sayfalar'][sf]['baslik']})", key=f"{m}_devam", on_click=_sy_ac, args=(m, son, sf), use_container_width=True, type="primary")
    with st.container(key=f"{m}row_k"):
        for kol, kt in zip(st.columns(2), kitaplar.values()):
            n = len(kt["sayfalar"])
            maks = min(int(il.get(kt["id"] + "_maks", 0)), n)
            with kol, st.container(key=f"kart_syk_{m}_{kt['id']}"):
                st.markdown(
                    f'<div class="sy-kp"><div class="sy-ke">{kt["emoji"]}</div><div class="sy-kt">{kt["ad"]}</div>'
                    f'<div class="sy-ka">{kt["alt"]}</div><div class="sy-kb"><i style="width:{round(100 * maks / n)}%"></i></div>'
                    f'<div class="sy-ka">{maks} / {n} sayfa</div></div>',
                    unsafe_allow_html=True)
                st.button("Aç", key=f"git_syk_{m}_{kt['id']}", on_click=_sy_ac, args=(m, kt["id"]))
    for kt in kitaplar.values():
        st.markdown(f"**{kt['emoji']} {kt['ad']}**: {kt['tanitim']}")
    with st.expander("İçindekiler"):
        for kt in kitaplar.values():
            st.markdown(f"**{kt['ad']}**")
            for i, p in enumerate(kt["sayfalar"]):
                st.button(f"{i + 1}. {p['baslik']}", key=f"{m}_ic_{kt['id']}_{i}", on_click=_sy_ac, args=(m, kt["id"], i), use_container_width=True)


def render_siyer():
    _kitap_oku("siyer")


def render_sahabe():
    _kitap_oku("sahabe")


AVATARLAR = ["🙂", "😊", "🧕", "🧔", "👦", "👧", "🌙", "⭐", "🕌", "📖", "🌹", "🕊️"]


def _pf_kaydet():
    ss = st.session_state
    set_prog("profil_bilgi", {"ad": ss.get("pf_ad", "").strip()[:30], "av": ss.get("pf_av", "🙂")})


def profil_bilgi():
    b = get_prog("profil_bilgi", {}) or {}
    return {"ad": b.get("ad", ""), "av": b.get("av", "🙂")}


def _pf_seri(donem):
    """Seçili dönemin sütun grafiği için (etiket, etkinlik) listesi ve dönem sınırları."""
    bugun = bugun_tr()
    gun_ad = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
    ay_ad = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    if donem == "Günlük":
        bas = bit = bugun
        seri = [(gun_ad[(bugun - timedelta(days=i)).weekday()], (bugun - timedelta(days=i), bugun - timedelta(days=i))) for i in range(6, -1, -1)]
    elif donem == "Haftalık":
        pzt = bugun - timedelta(days=bugun.weekday())
        bas, bit = pzt, bugun
        seri = [(f"{(pzt - timedelta(weeks=i)).day}.{(pzt - timedelta(weeks=i)).month}", (pzt - timedelta(weeks=i), pzt - timedelta(weeks=i) + timedelta(days=6))) for i in range(7, -1, -1)]
    elif donem == "Aylık":
        bas, bit = bugun.replace(day=1), bugun
        seri = []
        for i in range(11, -1, -1):
            y, m = bugun.year, bugun.month - i
            while m <= 0:
                m += 12
                y -= 1
            ilk = date(y, m, 1)
            son = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
            seri.append((ay_ad[m - 1], (ilk, son)))
    else:
        bas, bit = date(bugun.year, 1, 1), bugun
        seri = [(str(bugun.year - i), (date(bugun.year - i, 1, 1), date(bugun.year - i, 12, 31))) for i in range(4, -1, -1)]
    return bas, bit, seri


def render_profil():
    st.title("👤 Profilim")
    ss = st.session_state
    b = profil_bilgi()
    ss.setdefault("pf_ad", b["ad"])
    ss.setdefault("pf_av", b["av"] if b["av"] in AVATARLAR else AVATARLAR[0])
    seri_gun = aktivite_seri()
    ad = (b["ad"] or "Adınızı yazın")
    st.markdown(
        f'<div class="pf-ust"><div class="pf-av">{ss["pf_av"]}</div><div><div class="pf-ad">{ad}</div>'
        f'<div class="pf-alt">Profil kodu: <b>{ss.get("profil", "ben")}</b> · 🔥 {seri_gun} gün üst üste</div></div></div>',
        unsafe_allow_html=True)
    with st.expander("Adı ve simgeyi değiştir"):
        st.text_input("Görünen ad", key="pf_ad", on_change=_pf_kaydet, max_chars=30)
        st.radio("Simge", AVATARLAR, key="pf_av", horizontal=True, on_change=_pf_kaydet)
        st.caption("Profil kodu (kenar menüdeki \"Profil adı\") ilerlemenizin hangi dosyada tutulacağını belirler. Görünen ad yalnızca ekranda gösterilir.")
    donem = st.radio("Dönem", ["Günlük", "Haftalık", "Aylık", "Yıllık"], horizontal=True, key="pf_donem", label_visibility="collapsed")
    bas, bit, seri = _pf_seri(donem)
    sonuc = aktivite_toplam(bas, bit)
    baslik = {"Günlük": "Bugün", "Haftalık": "Bu hafta", "Aylık": "Bu ay", "Yıllık": "Bu yıl"}[donem]
    kutular = "".join(
        f'<div class="pf-k"><span>{ic}</span><b>{sonuc[t]}</b><small>{ad_}</small></div>' for t, ic, ad_ in AK_TURLER)
    kutular += f'<div class="pf-k"><span>📿</span><b>{sonuc["zikir"]}</b><small>Zikir (adet)</small></div>'
    st.markdown(f'<div class="pf-bas">{baslik}: {aktivite_etkinlik(sonuc)} etkinlik</div><div class="pf-g">{kutular}</div>', unsafe_allow_html=True)
    degerler = [(et, aktivite_etkinlik(aktivite_toplam(*r))) for et, r in seri]
    mx = max([v for _, v in degerler] + [1])
    cubuk = "".join(
        f'<div class="pf-c{" son" if i == len(degerler) - 1 else ""}"><em>{v}</em><i style="height:{max(4, round(100 * v / mx))}%"></i><span>{et}</span></div>'
        for i, (et, v) in enumerate(degerler))
    st.markdown(f'<div class="pf-bas">Etkinlik grafiği</div><div class="pf-gr">{cubuk}</div>', unsafe_allow_html=True)
    tum = aktivite_toplam(date(2000, 1, 1), bugun_tr())
    st.caption(f"Tüm zamanlar: {aktivite_etkinlik(tum)} etkinlik, {tum['zikir']} zikir. Etkinlik, o gün açılan benzersiz sayfa, kıssa, dua, sûre ve tesbihat adımı sayısıdır (aynı öğe bir günde bir kez sayılır).")
    with st.expander("Tür tür tüm zamanlar"):
        for t, ic, ad_ in AK_TURLER:
            st.write(f"{ic} {ad_}: **{tum[t]}**")
        st.write(f"📿 Zikir: **{tum['zikir']}** adet")
    st.caption("Veriler günlük kaydedilir ve profil koduna bağlıdır. GitHub ayarı açıksa bulutta saklanır.")
    st.button("🚪 Oturumu kapat", key="cikis_profil", on_click=_cikis, use_container_width=True)


def render_kissalar():
    st.title("📚 Kıssalar ve Hikâyeler")
    kid = st.session_state.get("kissa_ac")
    sec = next((k for k in d.KISSALAR if k["id"] == kid), None)
    if sec:
        st.button("◀ Tüm kıssalar", key="kissa_geri", on_click=_kissa_ac, args=(None,))
        aktivite_kaydet("kissa", sec["id"])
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
    "siyer": ("🕌", "Peygamberimizin Hayatı", "Mekke ve Medine hayatı, iki kitap", "render_siyer"),
    "sahabe": ("🌟", "Hayâtü's-Sahâbe", "Sahâbenin hayatı, menüden seçerek", "render_sahabe"),
    "profil": ("👤", "Profilim", "Günlük, haftalık, aylık, yıllık", "render_profil"),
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
    ("Kur'an öğren", "#1b7f5a", ["elifba", "cuzler", "anliyorum", "kissalar", "siyer", "sahabe", "tecvid", "sureler", "hatim"]),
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


def _profil_seridi():
    b = profil_bilgi()
    bugun = aktivite_toplam(bugun_tr(), bugun_tr())
    seri = aktivite_seri()
    selam = f"Merhaba, {b['ad']}" if b["ad"] else "Profilini oluştur"
    with st.container(key="kart_profil"):
        st.markdown(
            f'<div class="kt"><div class="kt-ic">{b["av"]}</div>'
            f'<div class="kt-b"><div class="kt-t">{selam}</div><div class="kt-d">Bugün {aktivite_etkinlik(bugun)} etkinlik, {bugun["zikir"]} zikir · 🔥 {seri} gün</div></div>'
            '<div class="kt-go">›</div></div>', unsafe_allow_html=True)
        st.button("Profilim", key="git_profil", on_click=_git, args=("profil",))


def ana_sayfa():
    renk_css = "".join(f".st-key-kart_{k}{{--c:{renk}}}" for _, renk, anahtarlar in GRUPLAR for k in anahtarlar) + ".st-key-kart_profil{--c:#7c3aed}"
    st.markdown(f"<style>{renk_css}</style>", unsafe_allow_html=True)
    st.markdown(
        '<div class="hero"><h1>Kur\'an Öğreniyorum</h1>'
        "<p>Elifbadan hatme, namaz vakitlerinden umre rehberine tek yerde.</p></div>",
        unsafe_allow_html=True,
    )
    _profil_seridi()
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


def _cikis():
    """Oturumu kapatır: bekleyen kaydı yazar, ekrandaki tüm durumu temizler ve giriş ekranını açar."""
    ss = st.session_state
    try:
        kaydet_bulut()
    except Exception:
        pass
    for k in list(ss.keys()):
        del ss[k]
    ss["giris_gerek"] = True


def _giris(ad=None):
    ss = st.session_state
    ad = ss.get("giris_ad", "") if ad is None else ad
    p = re.sub(r"[^a-z0-9_-]", "", str(ad).lower())[:30] or "ben"
    for k in list(ss.keys()):
        del ss[k]
    ss["profil"] = p


def giris_ekrani():
    st.markdown(
        '<div class="hero"><h1>Kur\'an Öğreniyorum</h1><p>Oturum kapatıldı. Devam etmek için profil adını yaz.</p></div>',
        unsafe_allow_html=True)
    st.text_input("Profil adı", key="giris_ad", help="Harf, rakam, - ve _ kullanın. Her profilin ilerlemesi ayrı tutulur.", max_chars=30)
    st.button("Giriş yap", key="giris_btn", on_click=_giris, type="primary", use_container_width=True)
    st.button("Varsayılan profille devam et (ben)", key="giris_ben", on_click=_giris, args=("ben",), use_container_width=True)
    st.caption("Şifre yoktur; profil adı yalnızca ilerlemenin hangi dosyada tutulacağını belirler. Aynı adı bilen kişi aynı ilerlemeyi görür.")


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
    if st.session_state.get("giris_gerek"):
        giris_ekrani()
        return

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
        st.button("🚪 Oturumu kapat", key="cikis_yan", on_click=_cikis, use_container_width=True)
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
