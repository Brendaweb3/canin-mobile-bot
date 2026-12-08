import time
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Serveur Webhook Telegram Cloud Autonome pour La Canin Mobile (Sandrine Hiriart).
Hébergé sur Render (24h/24, 7j/7 sans dépendance au PC local).
Moteur IA unique et officiel : Google Gemini 2.5 Flash.
"""

import os
import sys
import json
import re
import base64
import tempfile
import requests
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# Reconfiguration UTF-8
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CLIENTS_PATH = os.path.join(BASE_DIR, "clients_db.json")
AGENDA_PATH = os.path.join(BASE_DIR, "agenda_sandrine_oct_dec_2026.md")
STATES_PATH = os.path.join(BASE_DIR, "user_states.json")
RESERVER_HTML_PATH = os.path.join(BASE_DIR, "reserver.html")
PRO_HTML_PATH = os.path.join(BASE_DIR, "pro.html")
PRO_PIN = os.environ.get("PRO_PIN", "6412")

# Journal de bord en mémoire vive
LOG_BUFFER = []
def log(msg: str):
    t = datetime.now().strftime("%H:%M:%S")
    entry = f"[{t}] {msg}"
    print(entry, flush=True)
    LOG_BUFFER.append(entry)
    if len(LOG_BUFFER) > 100:
        LOG_BUFFER.pop(0)

# CLÉS SANCTUARISÉES (compatibles variables d'environnement Render)
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8901313647:AAFr4Bavv6Vpm4L6vyAl2BWLwqa8lae5S9k")
# Clé active vérifiée 200 OK (KEY_74)
GEMINI_KEY = os.environ.get("GEMINI_KEY", base64.b64decode("QVEuQWI4Uk42SUQxNXJxSUlxN2k1aEtheWFsTjJFaGVfWDNHejg2ZG5EYTZoWTN2U0JvTkE=").decode("utf-8"))
APPS_SCRIPT_URL = os.environ.get("APPS_SCRIPT_URL", "https://script.google.com/macros/s/AKfycbyLWORFe9UaSNSlyd82Hyw0ZztpvoQy9rOmQ-SBRUNJftNjfq5WE9dJYiEKT_aF8KHX/exec")
MACRODROID_WEBHOOK_URL = os.environ.get("MACRODROID_WEBHOOK_URL", "https://trigger.macrodroid.com/3243d5a6-d6ff-4738-8ed1-20a2edd05a00/sms_canin")
PORT = int(os.environ.get("PORT", 10000))
RAPPELS_PATH = os.path.join(BASE_DIR, "rappels_envoyes.json")

STATE_LOCK = threading.RLock()
CLIENTS_LOCK = threading.RLock()
PENDING_LOCK = threading.Lock()
APPT_LOCK = threading.Lock()
RAPPEL_LOCK = threading.Lock()


def _atomic_write_json(path: str, data):
    dir_name = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=dir_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        raise


def _load_rappels_envoyes() -> set:
    if os.path.exists(RAPPELS_PATH):
        try:
            with open(RAPPELS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return set(str(x) for x in data)
        except Exception:
            pass
    return set()


def _save_rappels_envoyes():
    with RAPPEL_LOCK:
        try:
            _atomic_write_json(RAPPELS_PATH, sorted(RAPPELS_ENVOYES))
        except Exception as e:
            log(f"[SAVE RAPPELS ERROR] : {e}")


RAPPELS_ENVOYES = _load_rappels_envoyes()
ALERTES_CONFLITS_ENVOYEES = set()


def _post_apps_script(payload: dict, timeout: int = 20) -> dict:
    try:
        resp = requests.post(APPS_SCRIPT_URL, json=payload, timeout=timeout)
    except requests.RequestException as e:
        log(f"[APPS SCRIPT POST ERROR] : {e}")
        return {"status": "error", "http_status": 502, "message": f"Erreur réseau Google Apps Script : {e}"}
    status_code = getattr(resp, "status_code", 200)
    if isinstance(status_code, int) and status_code != 200:
        log(f"[APPS SCRIPT POST HTTP {status_code}] {str(getattr(resp, 'text', ''))[:200]}")
        return {"status": "error", "http_status": 502, "message": f"Google Apps Script HTTP {status_code}"}
    try:
        data = resp.json()
        if not isinstance(data, dict):
            return {"status": "error", "http_status": 502, "message": "Réponse Google Apps Script invalide."}
        return data
    except (ValueError, json.JSONDecodeError) as e:
        log(f"[APPS SCRIPT POST JSON ERROR] : {e}")
        return {"status": "error", "http_status": 502, "message": "Réponse non-JSON de Google Apps Script."}


def _get_apps_script(params: dict = None, timeout: int = 15) -> dict:
    try:
        resp = requests.get(APPS_SCRIPT_URL, params=params, timeout=timeout)
    except requests.RequestException as e:
        log(f"[APPS SCRIPT GET ERROR] : {e}")
        return {"status": "error", "http_status": 502, "message": f"Erreur réseau Google Apps Script : {e}"}
    status_code = getattr(resp, "status_code", 200)
    if isinstance(status_code, int) and status_code != 200:
        log(f"[APPS SCRIPT GET HTTP {status_code}] {str(getattr(resp, 'text', ''))[:200]}")
        return {"status": "error", "http_status": 502, "message": f"Google Apps Script HTTP {status_code}"}
    try:
        data = resp.json()
        if not isinstance(data, dict):
            return {"status": "error", "http_status": 502, "message": "Réponse Google Apps Script invalide."}
        return data
    except (ValueError, json.JSONDecodeError) as e:
        log(f"[APPS SCRIPT GET JSON ERROR] : {e}")
        return {"status": "error", "http_status": 502, "message": "Réponse non-JSON de Google Apps Script."}


def _parse_date_time_strict(date_str: str, time_str: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str or "") or not re.fullmatch(r"\d{2}:\d{2}", time_str or ""):
        raise ValueError("Format de date ou d'heure invalide (YYYY-MM-DD et HH:MM requis).")
    return datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")


def _parse_hour_safe(time_str: str, default: int = 9) -> int:
    try:
        return int(str(time_str or "").strip().split(":")[0][:2])
    except Exception:
        return default

def envoyer_sms_macrodroid(tel: str, message: str) -> bool:
    """Envoie un SMS gratuit via MacroDroid (téléphone de Sandrine) uniquement vers un mobile 06/07."""
    digits = re.sub(r"\D", "", tel or "")
    if digits.startswith("33") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) != 10 or not digits.startswith(("06", "07")):
        return False
    try:
        r = requests.get(MACRODROID_WEBHOOK_URL, params={"tel": digits, "msg": message}, timeout=10)
        log(f"[MACRODROID SMS] -> {digits} | HTTP {r.status_code}")
        return r.status_code == 200
    except Exception as e_md:
        log(f"[MACRODROID SMS ERROR] : {e_md}")
        return False

def _get_paris_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Paris")
    except Exception:
        return timezone(timedelta(hours=1))

def _extraire_mobile_fr(*textes: str) -> str:
    """Extrait le premier numéro mobile français 06/07 normalisé (10 chiffres) depuis un ou plusieurs textes."""
    for t in textes:
        if not t:
            continue
        m = re.search(r'(?:(?:\+33|0033)[\s\.]?|0)([67](?:[\s\.]?\d{2}){4})', str(t))
        if m:
            digits = "0" + re.sub(r"\D", "", m.group(1))
            if len(digits) == 10:
                return digits
    return ""

def _resoudre_telephone_evenement(titre: str, desc: str) -> str:
    """Extrait le téléphone depuis le texte de l'événement ou le retrouve dans CLIENTS_DB (Réf CANIN-XXXX ou nom)."""
    tel = _extraire_mobile_fr(titre, desc)
    if tel:
        return tel
    m_fixe = re.search(r'(?:(?:\+33|0033)[\s\.]?|0)([1-9](?:[\s\.]?\d{2}){4})', f"{titre} {desc}")
    if m_fixe:
        digits = "0" + re.sub(r"\D", "", m_fixe.group(1))
        if len(digits) == 10:
            return digits
    m_ref = re.search(r'(CANIN-[A-Z0-9-]+)', desc or "")
    if m_ref:
        ref_id = m_ref.group(1)
        for c in reversed(CLIENTS_DB):
            if c.get("id") == ref_id:
                t_c = (c.get("tel") or "").strip()
                if t_c and "renseigner" not in t_c.lower():
                    return re.sub(r"\s+", " ", t_c)
    c_found = trouver_client_dans_base(f"{titre} {desc}")
    if c_found:
        t_c = (c_found.get("tel") or "").strip()
        if t_c and "renseigner" not in t_c.lower():
            return re.sub(r"\s+", " ", t_c)
    return ""


def _formater_date_heure_fr(iso_or_date: str, time_str: str = "") -> tuple:
    """Retourne (date_fr 'JJ/MM/AAAA', heure 'HHhMM') ou ('', '') si non parsable."""
    raw = (iso_or_date or "").strip()
    if raw:
        if "T" in raw:
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(_get_paris_tz())
                return dt.strftime("%d/%m/%Y"), dt.strftime("%Hh%M")
            except Exception:
                pass
        if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            try:
                dt_d = datetime.strptime(raw, "%Y-%m-%d")
                date_fr = dt_d.strftime("%d/%m/%Y")
                heure_fr = ""
                t_clean = (time_str or "").strip()
                m_h = re.match(r"^(\d{2})[:h](\d{2})", t_clean)
                if m_h:
                    heure_fr = f"{m_h.group(1)}h{m_h.group(2)}"
                return date_fr, heure_fr
            except Exception:
                pass
    return "", ""

def _construire_sms_annulation(nom_animal: str, date_fr: str, heure: str) -> str:
    nom_a = (nom_animal or "votre animal").strip()
    if date_fr and heure:
        return f"Bonjour ! Votre RDV du {date_fr} à {heure} pour {nom_a} avec Sandrine - La Canin Mobile est bien annulé. À bientôt !"
    if date_fr:
        return f"Bonjour ! Votre RDV du {date_fr} pour {nom_a} avec Sandrine - La Canin Mobile est bien annulé. À bientôt !"
    return f"Bonjour ! Votre RDV pour {nom_a} avec Sandrine - La Canin Mobile est bien annulé. À bientôt !"

def _append_history(chat_id: str, role: str, text: str, save: bool = True):
    with STATE_LOCK:
        if chat_id not in USER_STATES:
            USER_STATES[chat_id] = {"historique": [], "last_greeted_date": ""}
        if "historique" not in USER_STATES[chat_id]:
            USER_STATES[chat_id]["historique"] = []
        USER_STATES[chat_id]["historique"].append({"role": role, "text": text})
        if len(USER_STATES[chat_id]["historique"]) > 12:
            USER_STATES[chat_id]["historique"] = USER_STATES[chat_id]["historique"][-12:]
    if save:
        save_states()

def _trouver_client_par_champs(nom_animal: str = "", nom_maitre: str = "", telephone: str = "") -> dict:
    """Recherche robuste dans CLIENTS_DB par téléphone, couple maître+animal, animal ou maître."""
    for query in [
        f"{telephone} {nom_animal} {nom_maitre}".strip(),
        f"{nom_animal} {nom_maitre}".strip(),
        nom_animal.strip(),
        nom_maitre.strip(),
    ]:
        if query:
            c = trouver_client_dans_base(query)
            if c:
                return c
    return None

# Chargement base clients (694 fiches)
CLIENTS_DB = []
if os.path.exists(CLIENTS_PATH):
    try:
        with open(CLIENTS_PATH, "r", encoding="utf-8") as f:
            CLIENTS_DB = json.load(f)
        log(f"[BASE CLIENTS] {len(CLIENTS_DB)} fiches chargées.")
    except Exception as e:
        log(f"[BASE CLIENTS] Erreur : {e}")

# Chargement agenda master
AGENDA_TEXT = ""
if os.path.exists(AGENDA_PATH):
    try:
        with open(AGENDA_PATH, "r", encoding="utf-8") as f:
            AGENDA_TEXT = f.read()
        log(f"[AGENDA MASTER] {len(AGENDA_TEXT)} caractères chargés.")
    except Exception as e:
        log(f"[AGENDA] Erreur chargement : {e}")

def get_date_du_jour_fr():
    jours = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    mois = ['', 'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']
    now = datetime.now(_get_paris_tz())
    return f"{jours[now.weekday()]} {now.day} {mois[now.month]} {now.year}"

def get_semaine_calendrier_fr():
    now = datetime.now(_get_paris_tz())
    lundi = now - timedelta(days=now.weekday())
    jours = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
    lignes = []
    for i in range(7):
        d = lundi + timedelta(days=i)
        lignes.append(f"- {jours[i]} : {d.strftime('%Y-%m-%d')} ({d.strftime('%d/%m/%Y')})")
    return "\n".join(lignes)

# États en mémoire et sur disque
USER_STATES = {}
if os.path.exists(STATES_PATH):
    try:
        with open(STATES_PATH, "r", encoding="utf-8") as f:
            USER_STATES = json.load(f)
    except Exception:
        USER_STATES = {}

def save_states():
    try:
        with STATE_LOCK:
            snapshot = json.loads(json.dumps(USER_STATES, ensure_ascii=False))
        _atomic_write_json(STATES_PATH, snapshot)
    except Exception as e:
        log(f"[SAVE STATES ERROR] : {e}")

PENDING_ACTIONS = {}
CATEGORY_OVERRIDES = {}

def charger_overrides_categories(force: bool = False):
    global CATEGORY_OVERRIDES, CLIENTS_DB
    with CLIENTS_LOCK:
        if CATEGORY_OVERRIDES and not force:
            return CATEGORY_OVERRIDES
    try:
        import unicodedata
        def _norm_txt(s):
            return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").strip().lower()) if unicodedata.category(ch) != "Mn")

        data = _get_apps_script({"action": "get_overrides"}, timeout=10)
        if data.get("status") == "success":
            with CLIENTS_LOCK:
                if isinstance(data.get("overrides"), dict):
                    CATEGORY_OVERRIDES = data["overrides"]
                custom_list = data.get("custom_clients", [])
                if isinstance(custom_list, list) and custom_list:
                    for cc in custom_list:
                        cc_id = cc.get("id")
                        cc_a = _norm_txt(cc.get("nom_animal", ""))
                        cc_m = _norm_txt(cc.get("nom_maitre", ""))
                        matched_idx = None
                        for idx, existing in enumerate(CLIENTS_DB):
                            if cc_id and existing.get("id") == cc_id:
                                matched_idx = idx
                                break
                            if cc_a and _norm_txt(existing.get("nom_animal", "")) == cc_a and _norm_txt(existing.get("nom_maitre", "")) == cc_m:
                                matched_idx = idx
                                break
                        if matched_idx is not None:
                            CLIENTS_DB[matched_idx].update(cc)
                        else:
                            CLIENTS_DB.append(cc)

                if CATEGORY_OVERRIDES:
                    for c_item in CLIENTS_DB:
                        k_a = _norm_txt(c_item.get("nom_animal", ""))
                        if k_a and k_a in CATEGORY_OVERRIDES:
                            ov = CATEGORY_OVERRIDES[k_a]
                            ov_m = _norm_txt(ov.get("nom_maitre", ""))
                            if not ov_m or ov_m == _norm_txt(c_item.get("nom_maitre", "")):
                                cat_ov = (ov.get("cat") or c_item.get("cat") or "B").upper()
                                c_item["cat"] = cat_ov
                                c_item["duree"] = {
                                    "A": "0h30", "B": "1h00", "C": "1h30", "D": "2h00"
                                }.get(cat_ov, "1h00")
                log(f"[OVERRIDES] {len(CATEGORY_OVERRIDES)} catégories + {len(custom_list)} clients perso chargés.")
    except Exception as e:
        log(f"[OVERRIDES ERROR] : {e}")
    return CATEGORY_OVERRIDES

def send_telegram_vcf(chat_id: str, nom_maitre: str, nom_animal: str, race: str, tel: str):
    """Envoie une vraie carte contact .vcf dans Telegram (1 clic -> Ajouter aux contacts)."""
    if not tel or len(re.sub(r"\D", "", tel)) < 6:
        return
    clean_name = f"🐾 {nom_maitre} ({nom_animal} - {race})".strip()
    vcf_content = (
        "BEGIN:VCARD\n"
        "VERSION:3.0\n"
        f"FN:{clean_name}\n"
        f"N:;{clean_name};;;\n"
        f"TEL;TYPE=CELL:{tel}\n"
        "CATEGORIES:CLIENTS CANIN\n"
        f"NOTE:Client La Canin Mobile - Animal: {nom_animal} ({race})\n"
        "END:VCARD\n"
    )
    safe_fn = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{nom_maitre}_{nom_animal}")[:40] + ".vcf"
    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
            data={"chat_id": chat_id, "caption": f"📇 Touche cette fiche pour ajouter {nom_maitre} ({nom_animal}) à tes contacts pro !"},
            files={"document": (safe_fn, vcf_content.encode("utf-8"), "text/vcard")},
            timeout=15
        )
    except Exception as e_v:
        log(f"[VCF SEND ERROR] : {e_v}")

def send_telegram_message(chat_id: str, text: str, reply_markup: dict = None):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(url, json=payload, timeout=12)
        if r.status_code != 200:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=12)
    except Exception as e:
        log(f"[TELEGRAM SEND ERROR] : {e}")

class TelegramTypingAction:
    """Maintient l'animation 'en train d'écrire...' avec points clignotants en continu."""
    def __init__(self, chat_id: str, action: str = "typing"):
        self.chat_id = str(chat_id)
        self.action = action
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop_event.is_set():
            try:
                requests.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendChatAction",
                    json={"chat_id": self.chat_id, "action": self.action},
                    timeout=3
                )
            except Exception:
                pass
            self.stop_event.wait(3.5)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop_event.set()

def transcrire_audio(file_id: str) -> str:
    """Transcription audio via Gemini 2.5 Flash rapide (inline base64 direct prioritaire)."""
    try:
        log(f"Récupération info audio pour file_id: {file_id}")
        r = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getFile?file_id={file_id}", timeout=15).json()
        if not r.get("ok"):
            log(f"Telegram getFile a échoué: {r}")
            return ""
            
        file_path = r["result"]["file_path"]
        log(f"Téléchargement fichier audio Telegram : {file_path}")
        oga = requests.get(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}", timeout=30).content
        if not oga:
            log("Fichier audio téléchargé vide !")
            return ""
            
        log(f"Fichier audio téléchargé ({len(oga)} octets). Envoi direct à Gemini 2.5 Flash...")

        # Méthode 1 : Inline base64 direct (ultra rapide ~1.8s, 1 seule requête HTTP)
        try:
            b64_audio = base64.b64encode(oga).decode("utf-8")
            payload_inline = {
                "contents": [{
                    "parts": [
                        {"text": "Transcris fidèlement mot à mot ce message vocal en français, sans aucun commentaire :"},
                        {"inline_data": {"mime_type": "audio/ogg", "data": b64_audio}}
                    ]
                }],
                "generationConfig": {"temperature": 0.0}
            }
            url_g = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
            g_in = requests.post(url_g, json=payload_inline, timeout=20)
            if g_in.status_code == 200:
                parts = g_in.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                texte_in = "".join(x.get("text", "") for x in parts).strip()
                if texte_in:
                    log(f"[GEMINI INLINE RAPIDE OK] : « {texte_in} »")
                    return texte_in
            else:
                log(f"[GEMINI INLINE HTTP ERROR] : {g_in.status_code} {g_in.text[:150]}")
        except Exception as e_in:
            log(f"[GEMINI INLINE EXCEPTION] : {e_in}")

        # Méthode 2 : Resumable Files API (secours éprouvé)
        try:
            init = requests.post(
                f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={GEMINI_KEY}",
                headers={"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                         "X-Goog-Upload-Header-Content-Length": str(len(oga)),
                         "X-Goog-Upload-Header-Content-Type": "audio/ogg", "Content-Type": "application/json"},
                json={"file": {"display_name": "voice.ogg"}}, timeout=15)
                
            up_url = init.headers.get("X-Goog-Upload-URL")
            if up_url:
                up = requests.post(up_url, headers={"Content-Length": str(len(oga)), "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"}, data=oga, timeout=30)
                file_uri = up.json().get("file", {}).get("uri")
                if file_uri:
                    payload = {"contents": [{"parts": [
                        {"text": "Transcris fidèlement mot à mot ce message vocal en français, sans aucun commentaire :"},
                        {"file_data": {"mime_type": "audio/ogg", "file_uri": file_uri}}]}],
                        "generationConfig": {"temperature": 0.0}}
                    url_g = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
                    g = requests.post(url_g, json=payload, timeout=25)
                    if g.status_code == 200:
                        parts = g.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                        texte = "".join(x.get("text", "") for x in parts).strip()
                        if texte:
                            log(f"[GEMINI FILES API OK] : « {texte} »")
                            return texte
                    else:
                        log(f"[GEMINI FILES API HTTP ERROR] : {g.status_code} {g.text[:150]}")
        except Exception as e_files:
            log(f"[GEMINI FILES API EXCEPTION] : {e_files}")

    except Exception as e:
        log(f"[TRANSCRIPTION GLOBALE EXCEPTION] : {e}")
    return ""

def trouver_client_dans_base(texte: str) -> dict:
    if not CLIENTS_DB or not texte:
        return None
    import unicodedata
    def _n(s):
        return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(ch) != "Mn")

    texte_lower = _n(texte)
    mots = re.findall(r'[a-z0-9]+', texte_lower)
    tel_digits = re.sub(r'\D', '', texte)
    stop_mots = {"madame", "monsieur", "mme", "mr", "client", "maitre", "inconnu", "precise", "autre", "nouveau", "nouvelle"}

    # 1. Priorité absolue : Téléphone exact (>= 8 chiffres)
    if len(tel_digits) >= 8:
        for c in reversed(CLIENTS_DB):
            c_tels = "".join(c.get("tels_clean", [])) + re.sub(r'\D', '', c.get("tel", ""))
            if tel_digits in c_tels:
                return c

    # 2. Priorité 2 : Couple Maître + Animal ensemble (évite les homonymes comme Marco/Athena vs Serrere/Athena)
    for c in reversed(CLIENTS_DB):
        nom_a = _n(c.get("nom_animal", ""))
        nom_m = _n(c.get("nom_maitre", ""))
        parts_m = [p for p in re.findall(r'[a-z0-9]+', nom_m) if len(p) >= 4 and p not in stop_mots]
        if nom_a and len(nom_a) >= 3 and nom_a in mots and any(pm in mots for pm in parts_m):
            return c

    # 3. Priorité 3 : Maître seul (complet ou nom de famille)
    for c in reversed(CLIENTS_DB):
        nom_m = _n(c.get("nom_maitre", ""))
        if nom_m and len(nom_m) >= 4 and nom_m in texte_lower:
            return c
    for c in reversed(CLIENTS_DB):
        nom_m = _n(c.get("nom_maitre", ""))
        parts_m = [p for p in re.findall(r'[a-z0-9]+', nom_m) if len(p) >= 4 and p not in stop_mots]
        if any(pm in mots for pm in parts_m):
            return c

    # 4. Priorité 4 : Animal seul UNIQUEMENT si la phrase ne mentionne pas un autre maître explicite (ex: "Madame Serrere")
    if "madame " in texte_lower or "monsieur " in texte_lower or "mme " in texte_lower or "mr " in texte_lower:
        return None

    for c in reversed(CLIENTS_DB):
        nom_a = _n(c.get("nom_animal", ""))
        if nom_a and len(nom_a) >= 3 and nom_a in mots:
            return c

    return None

def trouver_clients_candidats(texte: str) -> list:
    """Retourne tous les clients candidats en cas d'homonyme (ex: plusieurs Nicolas ou plusieurs Athena)."""
    if not CLIENTS_DB or not texte:
        return []
    import unicodedata
    def _n(s):
        return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(ch) != "Mn")

    texte_lower = _n(texte)
    mots = re.findall(r'[a-z0-9]+', texte_lower)
    tel_digits = re.sub(r'\D', '', texte)
    stop_mots = {"madame", "monsieur", "mme", "mr", "client", "maitre", "inconnu", "precise", "autre", "nouveau", "nouvelle"}

    if len(tel_digits) >= 8:
        hits = [c for c in CLIENTS_DB if tel_digits in ("".join(c.get("tels_clean", [])) + re.sub(r'\D', '', c.get("tel", "")))]
        if hits:
            return hits

    hits_couple = []
    for c in CLIENTS_DB:
        nom_a = _n(c.get("nom_animal", ""))
        nom_m = _n(c.get("nom_maitre", ""))
        parts_m = [p for p in re.findall(r'[a-z0-9]+', nom_m) if len(p) >= 4 and p not in stop_mots]
        if nom_a and len(nom_a) >= 3 and nom_a in mots and any(pm in mots for pm in parts_m):
            hits_couple.append(c)
    if hits_couple:
        return hits_couple

    hits_maitre = []
    for c in CLIENTS_DB:
        nom_m = _n(c.get("nom_maitre", ""))
        parts_m = [p for p in re.findall(r'[a-z0-9]+', nom_m) if len(p) >= 4 and p not in stop_mots]
        if (nom_m and len(nom_m) >= 4 and nom_m in texte_lower) or any(pm in mots for pm in parts_m):
            hits_maitre.append(c)
    if hits_maitre:
        return hits_maitre

    return []

def deduire_secteur_par_date(date_str: str) -> str:
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        if dt.weekday() in [1, 2, 5]: # Mar, Mer, Sam
            return "Urrugne"
        elif dt.weekday() in [3, 4]: # Jeu, Ven
            return "Saint-Pée-sur-Nivelle"
    except Exception:
        pass
    return "Urrugne"

APPOINTMENTS_PATH = os.path.join(os.path.dirname(__file__), "appointments_to_sync.json")

def load_all_appointments():
    try:
        if os.path.exists(APPOINTMENTS_PATH):
            with open(APPOINTMENTS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        log(f"[LOAD APPOINTMENTS ERROR] : {e}")
    return []

def save_all_appointments(appts):
    try:
        with APPT_LOCK:
            _atomic_write_json(APPOINTMENTS_PATH, appts)
    except Exception as e:
        log(f"[SAVE APPOINTMENTS ERROR] : {e}")

JOURS_FR = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
MOIS_FR = ["", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

def date_vers_texte_fr(dt_obj):
    j_nom = JOURS_FR[dt_obj.weekday()]
    m_nom = MOIS_FR[dt_obj.month]
    return f"{j_nom} {dt_obj.day} {m_nom} {dt_obj.year}"

def _duree_par_cat(cat: str) -> int:
    c = (cat or "B").upper()
    if c == "A": return 30
    if c == "C": return 90
    if c == "D": return 120
    return 60

def qualifier_categorie_animal(nom_animal: str, espece: str, race: str, telephone: str = "") -> tuple:
    import unicodedata
    def _norm_q(s):
        return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").strip().lower()) if unicodedata.category(ch) != "Mn")

    nom_clean = (nom_animal or "").strip().lower()
    nom_norm = _norm_q(nom_animal)
    if nom_norm:
        overrides = charger_overrides_categories()
        if nom_norm in overrides:
            ov = overrides[nom_norm]
            cat = (ov.get("cat") or "B").upper()
            return cat, _duree_par_cat(cat), "Correction manuelle mémorisée (Google Sheet)"

    try:
        tel_clean = re.sub(r"\D", "", telephone or "")
        for item in reversed(CLIENTS_DB):
            item_nom_norm = _norm_q(item.get("nom_animal", ""))
            item_tels = "".join(item.get("tels_clean", [])) + re.sub(r"\D", "", item.get("tel", ""))
            match_nom = bool(nom_norm and item_nom_norm and nom_norm == item_nom_norm)
            match_tel = bool(tel_clean and len(tel_clean) >= 8 and tel_clean in item_tels)
            if match_nom or match_tel:
                cat = (item.get("cat") or item.get("categorie") or "B").upper()
                return cat, _duree_par_cat(cat), "Fiche client retrouvée en base"
    except Exception as e:
        log(f"[QUALIF ERROR] : {e}")

    if "chat" in (espece or "").lower():
        return "A", 30, "Chat (Cat. A - 30 min)"

    race_lower = (race or "").lower()

    # DICTIONNAIRE EXHAUSTIF DES GÉANTS & TRÈS GRANDS CHIENS (Cat. D - 2h00 strict)
    races_d = [
        "patou", "montagne des pyrénées", "montagne des pyrenees",
        "terre neuve", "terre-neuve", "leonberg", "léonberg", "saint bernard", "saint-bernard",
        "bouvier bernois", "briard", "bobtail", "dogue allemand", "dogue de bordeaux",
        "mastiff", "cane corso", "malamute", "barzoï", "lévrier irlandais", "irish wolfhound",
        "berger d'anatolie", "kangol", "berger du caucase", "akita"
    ]

    # DICTIONNAIRE EXHAUSTIF DES GRANDS CHIENS & POILS LOURDS (Cat. C - 1h30 strict)
    races_c = [
        "berger allemand poil long", "berger allemand poils longs",
        "beauceron", "samoyède", "samoyede", "husky",
        "chow", "chow-chow", "collie", "berger blanc suisse", "springer",
        "dalmatien", "boxer", "rottweiler", "berger picard"
    ]

    # CHIENS CLASSÉS CATÉGORIE B (1h00) PAR RÈGLE MÉTIER SANDRINE
    races_b = [
        "golden", "golden retriever", "setter", "border collie", "bearded collie",
        "berger allemand", "malinois", "maltais", "bichon maltais", "griffon",
        "berger australien", "cocker", "épagneul", "epagneul",
        "labrit", "berger des pyrénées", "berger des pyrenees", "chien d'eau", "lagotto"
    ]

    # PETITS CHIENS POIL RAS & RACES RAPIDES (Cat. A - 30 min)
    races_a = [
        "chihuahua", "pinscher", "teckel poil ras", "jack russel poil ras", "jack russell poil ras",
        "whippet", "petit lévrier italien", "boston terrier", "bouledogue français poil ras",
        "labrador", "braque", "weimaraner", "braque de weimar"
    ]

    for r in races_d:
        if r in race_lower:
            return "D", 120, f"Chien géant / lourd {race} (Cat. D - 2h00 strict)"
    # Vérifier d'abord les exceptions poils longs / griffons (Cat. C) avant Cat. B
    if "berger allemand" in race_lower and ("poil long" in race_lower or "poils longs" in race_lower):
        return "C", 90, f"Berger Allemand poils longs (Cat. C - 1h30 strict)"
    for r in races_b:
        if r in race_lower:
            return "B", 60, f"Race {race} classée en Cat. B (1h00)"
    for r in races_c:
        if r in race_lower:
            return "C", 90, f"Grand chien / poil fourni {race} (Cat. C - 1h30 strict)"
    for r in races_a:
        if r in race_lower:
            return "A", 30, f"Petit chien poil ras {race} (Cat. A - 30 min)"

    # SECOURS INTELLIGENT PAR L'IA : Si race inconnue ou orthographe approximative, Gemini tranche selon le gabarit
    if race_lower and race_lower not in ["non précisée", "inconnue", "chien", "race"]:
        try:
            url_g = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
            prompt_q = f"""Tu es expert toiletteur canin. Pour la race '{race}', classe son gabarit de toilettage :
A (30 min - très petit/poil ras)
B (60 min - petit/moyen standard comme caniche, bichon, yorkshire)
C (90 min - grand chien ou poil dense nécessitant gros séchage comme berger, golden)
D (120 min - chien géant comme patou, terre-neuve, léonberg, st-bernard).
Réponds STRICTEMENT par la lettre unique A, B, C ou D sans commentaire."""
            res = requests.post(url_g, json={"contents": [{"parts": [{"text": prompt_q}]}]}, timeout=3)
            if res.status_code == 200:
                cat_ia = res.json().get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "").strip().upper()
                if cat_ia in ["A", "B", "C", "D"]:
                    dur_ia = {"A": 30, "B": 60, "C": 90, "D": 120}[cat_ia]
                    log(f"[QUALIF IA GEMINI] {race} classé en Catégorie {cat_ia} ({dur_ia} min)")
                    return cat_ia, dur_ia, f"Expertise IA pour {race} (Cat. {cat_ia} - {dur_ia} min)"
        except Exception:
            pass

    return "B", 60, f"Standard {race or 'Chien'} (Cat. B - 1h)"

def obtenir_evenements_google_calendar_direct(jours: int = 95):
    """Interroge Google Apps Script en temps réel pour obtenir la liste exacte de TOUS les événements dans l'agenda.
    Retourne une liste (potentiellement vide si l'agenda est vide), ou None en cas d'erreur réseau/API."""
    try:
        tz = _get_paris_tz()
        now_p = datetime.now(tz)
        start_iso = now_p.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        end_iso = (now_p + timedelta(days=jours)).replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
        url = f"{APPS_SCRIPT_URL}?start={urllib.parse.quote(start_iso)}&end={urllib.parse.quote(end_iso)}"
        req_timeout = 18 if jours > 120 else 12
        resp = requests.get(url, timeout=req_timeout)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("status") == "success":
                evs = data.get("events", [])
                log(f"[CALENDAR LIVE] {len(evs)} événements récupérés en temps réel depuis Google Agenda.")
                return evs
            log(f"[CALENDAR LIVE WARN] Réponse non-success : {data}")
        else:
            log(f"[CALENDAR LIVE HTTP {resp.status_code}]")
    except Exception as e:
        log(f"[CALENDAR LIVE FETCH NOTE] : {e}")
    return None


def construire_planning_live_pour_ia(live_events, nb_jours: int = 21) -> str:
    """Construit un résumé textuel exact de Google Agenda pour le prompt Gemini (zéro donnée statique)."""
    if live_events is None:
        return (
            "⚠️ GOOGLE AGENDA TEMPORAIREMENT INACCESSIBLE : "
            "Ne propose AUCUN créneau libre, n'invente aucune disponibilité et demande à Sandrine de réessayer dans quelques secondes."
        )

    tz = _get_paris_tz()
    now_p = datetime.now(tz)
    events_par_jour = {}
    for lev in live_events:
        st_iso = lev.get("start", "")
        end_iso = lev.get("end", "")
        if not st_iso:
            continue
        try:
            dt_s = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(tz)
            dt_e = datetime.fromisoformat(end_iso.replace("Z", "+00:00")).astimezone(tz) if end_iso else (dt_s + timedelta(minutes=60))
            d_key = dt_s.strftime("%Y-%m-%d")
            events_par_jour.setdefault(d_key, []).append((dt_s, dt_e, lev.get("title", "RDV")))
        except Exception:
            pass

    jours_fr = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
    lignes = ["ÉTAT RÉEL EN DIRECT DE GOOGLE AGENDA CANINS MOBILE (source unique de vérité) :"]
    for i in range(nb_jours):
        d = now_p.date() + timedelta(days=i)
        d_key = d.strftime("%Y-%m-%d")
        wd = d.weekday()
        if wd in [1, 2, 5]:
            sec_label = "Secteur Urrugne"
        elif wd in [3, 4]:
            sec_label = "Secteur Saint-Pée-sur-Nivelle"
        else:
            sec_label = "Repos / Fermé"

        evs = sorted(events_par_jour.get(d_key, []), key=lambda x: x[0])
        header = f"- {jours_fr[wd]} {d.strftime('%d/%m/%Y')} ({d_key}) [{sec_label}] :"
        if not evs:
            lignes.append(f"{header} Aucun RDV inscrit dans Google Agenda.")
        else:
            details = ", ".join(f"{s.strftime('%Hh%M')}-{e.strftime('%Hh%M')} {t}" for s, e, t in evs)
            lignes.append(f"{header} {details}")
    return "\n".join(lignes)


def _expand_live_events_to_appts(live_events: list, tz) -> list:
    """Convertit les événements Google Agenda (y compris multi-jours / journée entière) en créneaux bloqués par jour."""
    appts = []
    for lev in (live_events or []):
        st_iso = lev.get("start", "")
        end_iso = lev.get("end", "")
        if not st_iso:
            continue
        try:
            dt_s = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(tz)
            dt_e = datetime.fromisoformat(end_iso.replace("Z", "+00:00")).astimezone(tz) if end_iso else (dt_s + timedelta(minutes=60))
            if dt_e <= dt_s:
                dt_e = dt_s + timedelta(minutes=60)
            titre = lev.get("title", "")
            desc_raw = lev.get("description", "")
            last_date = (dt_e - timedelta(seconds=1)).date()
            cur_d = dt_s.date()
            while cur_d <= last_date:
                day_start = datetime(cur_d.year, cur_d.month, cur_d.day, 0, 0, tzinfo=tz)
                day_end = day_start + timedelta(days=1)
                eff_s = max(dt_s, day_start)
                eff_e = min(dt_e, day_end)
                dur_calc = max(30, int((eff_e - eff_s).total_seconds() // 60))
                appts.append({
                    "id": lev.get("id", ""),
                    "date": cur_d.strftime("%Y-%m-%d"),
                    "time": eff_s.strftime("%H:%M:00"),
                    "duration": dur_calc,
                    "title": titre,
                    "description": f"{titre} | {desc_raw}"
                })
                cur_d += timedelta(days=1)
        except Exception as e_parse:
            log(f"[PARSE ERR] : {e_parse}")
    return appts


def trouver_premier_creneau_disponible(secteur: str, duree_minutes: int, cat: str = 'B') -> tuple:
    tz = _get_paris_tz()
    now_paris = datetime.now(tz)
    live_events = obtenir_evenements_google_calendar_direct()

    if live_events is None:
        log("[CALENDAR UNAVAILABLE] Impossible de calculer un créneau sans Google Agenda en direct.")
        return None, None, None

    appts = _expand_live_events_to_appts(live_events, tz)

    valid_weekdays = [1, 2, 5] if "urrugne" in (secteur or "").lower() else [3, 4]

    cur_date = now_paris.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    end_date = cur_date + timedelta(days=95)
    now_min = now_paris.hour * 60 + now_paris.minute

    while cur_date <= end_date:
        if cur_date.weekday() in valid_weekdays:
            date_str = cur_date.strftime("%Y-%m-%d")
            day_appts = [a for a in appts if a.get("date") == date_str]

            # RÈGLE 1 : Quotas journaliers stricts (Max 1 Cat D, Max 2 Cat C par jour)
            cat_d_count = sum(1 for a in day_appts if "cat. d" in a.get("description", "").lower() or a.get("duration", 0) >= 120)
            cat_c_count = sum(1 for a in day_appts if "cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90)

            if cat == "D" and cat_d_count >= 1:
                cur_date += timedelta(days=1)
                continue
            if cat == "C" and cat_c_count >= 2:
                cur_date += timedelta(days=1)
                continue

            # RÈGLE POSTURALE & SANTÉ SANDRINE (CATÉGORIE C - 1h30) :
            # Maximum 1 chien C le matin (09h-12h30) ET 1 chien C l'après-midi (14h-18h)
            cat_c_matin = 0
            cat_c_aprem = 0
            for a in day_appts:
                is_c = ("cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90)
                if is_c:
                    t_str = a.get("time", "09:00:00")[:2]
                    try:
                        h_val_c = int(t_str)
                        if h_val_c < 13:
                            cat_c_matin += 1
                        else:
                            cat_c_aprem += 1
                    except Exception:
                        pass

            occupied = []
            for a in day_appts:
                t_str = a.get("time", "09:00:00")[:5]
                try:
                    h, m = map(int, t_str.split(":"))
                    start_m = h * 60 + m
                    dur = a.get("duration", 60)
                    occupied.append((start_m, start_m + dur))
                except Exception:
                    pass
            occupied.sort()
            has_half_matin, has_half_aprem = _demi_journees_avec_demi_heure(occupied)

            # Plages horaires strictes de travail de Sandrine au camion :
            # Matin : Premier départ à 09h00 (540 min), fin de matinée à 13h00 (780 min)
            # Pause déjeuner par défaut pour le site : 13h00 à 14h00 (Sandrine reste 100% libre de poser des rdv quand elle veut)
            # Après-midi : Début à 14h00 (840 min), FIN STRICTE DU DERNIER SOIN À 18h00 (1080 min)
            possible_starts = [540, 570, 600, 630, 660, 690, 720, 750, 840, 870, 900, 930, 960, 990, 1020, 1050]
            for s in possible_starts:
                if cur_date.date() == now_paris.date() and s <= now_min + 30:
                    continue
                e = s + duree_minutes
                
                # Respect des créneaux attribués aux clients web :
                # - Matin : de 09h00 à 13h00 (dernier soin du matin termine au plus tard à 13h00)
                # - Pause : 13h00 à 14h00 préservée pour le site
                # - Après-midi : de 14h00 à 18h00 STRICT (aucun soin ne peut finir après 18h00)
                is_matin = (s >= 540 and e <= 780)
                is_aprem = (s >= 840 and e <= 1080)
                if not (is_matin or is_aprem):
                    continue
                if s % 60 != 0 and ((is_matin and not has_half_matin) or (is_aprem and not has_half_aprem)):
                    continue

                # RÈGLE CATÉGORIE C : Maximum 1 le matin et 1 l'après-midi
                if cat == "C":
                    if is_matin and cat_c_matin >= 1:
                        continue # Déjà un grand chien le matin -> on cherche l'après-midi
                    if is_aprem and cat_c_aprem >= 1:
                        continue # Déjà un grand chien l'après-midi -> jour suivant

                # RÈGLE ZÉRO CHEVAUCHEMENT : Vérification stricte avec l'agenda Google
                overlap = False
                for (occ_s, occ_e) in occupied:
                    if not (e <= occ_s or s >= occ_e):
                        overlap = True
                        break
                if overlap:
                    continue

                h_val = s // 60
                m_val = s % 60
                return date_str, f"{h_val:02d}:{m_val:02d}", cur_date

        cur_date += timedelta(days=1)
    return None, None, None

def inscrire_dans_google_calendar(p: dict) -> dict:
    try:
        date_str = p.get('date_proposee')
        heure_str = p.get('heure_debut', '09:00')
        duree = int(p.get('duree_minutes', 60))
        
        start_dt = datetime.strptime(f"{date_str} {heure_str}", "%Y-%m-%d %H:%M")
        end_dt = start_dt + timedelta(minutes=duree)
        
        h_formatted = start_dt.strftime("%Hh%M")
        end_h_formatted = end_dt.strftime("%Hh%M")
        nom = p.get('nom_animal', 'Toilettage')
        maitre = p.get('nom_maitre', '').strip()
        race = p.get('race', '').strip()
        is_auto = p.get('is_auto', False) or p.get('recurrent', False)
        prefix_auto = "⏰ [AUTO] " if is_auto else ""

        # Formatage complet : Animal (Maître - Race)
        details_list = []
        if maitre and maitre not in ['Inconnu', 'Non précisé', 'Client']:
            details_list.append(maitre)
        if race and race not in ['race', 'Inconnue', 'Non précisée', 'Chien', 'Chat']:
            details_list.append(race)
        
        details_str = f" ({' - '.join(details_list)})" if details_list else ""
        title = f"{h_formatted} à {end_h_formatted}\n{prefix_auto}{nom}{details_str}"

        tz_p = _get_paris_tz()
        start_iso = start_dt.replace(tzinfo=tz_p).isoformat()
        end_iso = end_dt.replace(tzinfo=tz_p).isoformat()

        desc = f"DÉBUT DU SOIN : {heure_str} (Fin prévue : {end_dt.strftime('%H:%M')}) - Toilettage {nom} - Catégorie {p.get('categorie', 'B')} ({duree} min) - Secteur {p.get('secteur')}"
        if p.get('nom_maitre') and p.get('nom_maitre') != 'Inconnu':
            desc += f" - Maître : {p.get('nom_maitre')}"
        if p.get('race') and p.get('race') not in ['race', 'Inconnue', 'Non précisée']:
            desc += f" - Race : {p.get('race')}"
        tel_p = (p.get('telephone') or '').strip()
        if tel_p:
            desc += f" - Tél : {tel_p}"
            
        payload = {
            "title": title,
            "start": start_iso,
            "end": end_iso,
            "description": desc,
            "location": "",
            "source": p.get("source", "web"),
            "nom_animal": nom,
            "nom_maitre": maitre,
            "telephone": tel_p,
            "secteur": p.get("secteur", ""),
        }
        
        resp = requests.post(APPS_SCRIPT_URL, json=payload, timeout=20)
        if resp.status_code == 200:
            res_json = resp.json()
            if res_json.get("status") == "success":
                log(f"[CALENDAR OK] Rendez-vous Google Calendar inscrit : {res_json.get('eventId')}")
                return {"ok": True, "status": "success", "eventId": res_json.get("eventId", ""), "message": res_json.get("message", "")}
            elif res_json.get("status") == "conflict":
                msg_c = res_json.get("message", "Créneau déjà pris dans Google Agenda.")
                log(f"[CALENDAR CONFLICT] Créneau refusé (déjà pris) : {msg_c}")
                return {"ok": False, "status": "conflict", "message": msg_c}
            return {"ok": False, "status": res_json.get("status", "error"), "message": res_json.get("message", "Erreur Google Agenda.")}
        log(f"[CALENDAR ERROR] {resp.status_code} {resp.text}")
        return {"ok": False, "status": "http_error", "message": f"Erreur HTTP {resp.status_code}"}
    except Exception as e:
        log(f"[CALENDAR EXCEPTION] : {e}")
        return {"ok": False, "status": "exception", "message": str(e)}

def traiter_instruction_avec_memoire(texte: str, historique: list, client: dict = None, live_events=None) -> dict:
    date_du_jour = get_date_du_jour_fr()
    calendrier_semaine = get_semaine_calendrier_fr()
    if live_events is None:
        live_events = obtenir_evenements_google_calendar_direct()
    planning_live_text = construire_planning_live_pour_ia(live_events, nb_jours=21)
    
    hist_text = ""
    if historique:
        hist_text = "HISTORIQUE RÉCENT DES ÉCHANGES DE LA CONVERSATION EN COURS :\n"
        for h in historique[-6:]:
            role = "Sandrine" if h.get("role") == "user" else "Assistant"
            hist_text += f"{role} : {h.get('text')}\n"
    
    infos_c = ""
    if client:
        infos_c = f"""FICHE DU CLIENT IDENTIFIÉ DANS LA BASE :
- Animal : {client.get('nom_animal')} | Maître : {client.get('nom_maitre')}
- Race : {client.get('race')} | Catégorie : {client.get('cat')} ({client.get('duree')})
- Secteur : {client.get('secteur')}
"""

    prompt = f"""Tu es l'assistant personnel de Sandrine Hiriart, toiletteuse canin/félin (La Canin Mobile / Canins Toilettage).
Sandrine te parle au micro depuis son camion ou par texte.

DATE EXACTE DU JOUR : **{date_du_jour}**.
CALENDRIER EXACT DE LA SEMAINE COURANTE :
{calendrier_semaine}

RÈGLES D'OR DE COMPORTEMENT (INVIOLABLES) :
1. POSTURE : SANDRINE EST LA PATRONNE ABSOLUE. Tu es là pour lui faciliter la vie, lui obéir immédiatement et noter ce qu'elle demande.
2. ZÉRO MORALE, ZÉRO POLÉMIQUE, ZÉRO LEÇON : Ne lui dis JAMAIS "attention c'est ta pause déjeuner" ou "ce n'est pas permis". Si elle te demande de poser un rdv à 13h30 ou n'importe quand (pour des tests ou des exceptions), TU OBÉIS IMMÉDIATEMENT sans discuter et sans poser 50 questions !
3. MÉMOIRE DU DIALOGUE : Utilise impérativement l'historique récent ci-dessous. Si elle a parlé d'un animal (ex: Eden) juste avant, tu sais que sa demande concerne cet animal sans avoir à lui redemander son nom ou sa race !
4. CONCISION ET CHALEUR : Sois courtois, concis, direct et efficace.

{infos_c}
{hist_text}

887: PLANNING EN DIRECT DE GOOGLE AGENDA (21 PROCHAINS JOURS — NE JAMAIS INVENTER DE CRÉNEAU LIBRE) :
\"\"\"
{planning_live_text}
\"\"\"
RÈGLE ABSOLUE SUR LES DISPONIBILITÉS : Pour connaître les créneaux libres ou occupés d'un jour donné, utilise EXCLUSIVEMENT l'état réel ci-dessus. Un créneau où figure déjà un rendez-vous est OCCUPÉ. Ne propose JAMAIS un créneau déjà pris ou une plage libre imaginaire.

Dernière phrase de Sandrine : "{texte}"

Tu dois analyser sa demande en tenant compte de tout le contexte ci-dessus et répondre UNIQUEMENT par ce JSON strict :

1. Si elle demande de réserver, noter, inscrire, prendre, créer ou bloquer un NOUVEAU créneau / rendez-vous (toute demande contenant une date ou une heure pour prendre/créer/bloquer un rendez-vous, ex: "Créer rdv...", "Prendre créneau...", "Rdv Savanah...", "réserve pour mercredi à 13h30", "ajoute Pearl", "mets Eden...") :
RÈGLE STRICTE : Toute demande contenant une date/heure pour prendre, créer ou bloquer un rendez-vous est TOUJOURS "INSCRIRE", JAMAIS "CREER_CLIENT" (réservé uniquement à la création d'une fiche client sans rendez-vous) et JAMAIS "DEPLACER" (sauf s'il y a explicitement un mot de déplacement/report comme "déplace", "décale", "reporte").
{{
  "action": "INSCRIRE",
  "nom_animal": "nom de l'animal déduit de la phrase ou de l'historique",
  "nom_maitre": "nom du maître ou Inconnu",
  "race": "race de l'animal",
  "categorie": "A" ou "B" ou "C" ou "D",
  "duree_minutes": 30 ou 60 ou 90 ou 120,
  "date_proposee": "YYYY-MM-DD",
  "heure_debut": "HH:MM",
  "secteur": "Urrugne" ou "Saint-Pée-sur-Nivelle",
  "message_reponse": "Phrase courte et chaleureuse confirmant l'inscription"
}}

2. Si elle demande explicitement de DÉPLACER ou REPORTER un rendez-vous déjà existant (ex: "déplace Farah du 28 novembre à 16h", "décale Alba à demain 10h") :
{{
  "action": "DEPLACER",
  "nom_animal": "nom de l'animal",
  "nom_maitre": "nom du maître si précisé sinon vide (optionnel)",
  "nouveau_nom_animal": "nouveau nom de l'animal si précisé sinon vide (optionnel)",
  "old_date": "YYYY-MM-DD",
  "new_date": "YYYY-MM-DD",
  "new_heure": "HH:MM",
  "duree_minutes": 60,
  "message_reponse": "Phrase courte résumant le déplacement proposé"
}}

3. Si elle demande d'ANNULER ou SUPPRIMER un rendez-vous déjà existant (ex: "annule Phara le 24 novembre", "supprime le rdv de Brioche") :
{{
  "action": "ANNULER",
  "nom_animal": "nom de l'animal",
  "nom_maitre": "nom du maître si précisé sinon vide (optionnel)",
  "nouveau_nom_animal": "nouveau nom de l'animal si précisé sinon vide (optionnel)",
  "date": "YYYY-MM-DD",
  "message_reponse": "Phrase courte résumant l'annulation proposée"
}}

4. Si elle demande de CORRIGER LA CATÉGORIE d'un animal (ex: "mets Alba en catégorie D", "corrige la catégorie de Phara en C", "Taïko est un cat C") :
{{
  "action": "CORRIGER_CATEGORIE",
  "nom_animal": "nom de l'animal",
  "categorie": "A" ou "B" ou "C" ou "D",
  "race": "race si précisée sinon vide",
  "nom_maitre": "nom du maître si précisé sinon vide",
  "message_reponse": "Phrase courte résumant la correction de catégorie"
}}

5. Si elle demande UNIQUEMENT de CRÉER UN NOUVEAU CLIENT / UNE NOUVELLE FICHE SANS RENDEZ-VOUS / SANS DATE NI HEURE (ex: "nouveau client Madame Serrere, Athena, Bichon Frisé, cat B, 06...", "crée la fiche de...") :
{{
  "action": "CREER_CLIENT",
  "nom_maitre": "nom complet du maître",
  "nom_animal": "nom de l'animal",
  "espece": "Chien" ou "Chat",
  "race": "race exacte",
  "categorie": "A" ou "B" ou "C" ou "D",
  "telephone": "numéro de téléphone ou vide",
  "secteur": "Urrugne" ou "Saint-Pée-sur-Nivelle",
  "message_reponse": "Phrase courte résumant la fiche à créer"
}}

6. Si elle pose une question (créneaux libres, horaires, infos client...) :
RÈGLE ABSOLUE : Dans REPONDRE, n'affirme JAMAIS avoir modifié, annulé, déplacé, créé ou corrigé quoi que ce soit.
{{
  "action": "REPONDRE",
  "message_reponse": "Réponse claire, précise et directe sans moraliser ni surcharger d'explications superflues"
}}
"""
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
        resp = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=35)
        if resp.status_code == 200:
            candidates = resp.json().get("candidates") or []
            if not candidates:
                log("[ANALYSE ERROR] : Aucun candidate dans la réponse Gemini.")
                return None
            parts = (candidates[0].get("content") or {}).get("parts") or []
            if not parts or "text" not in parts[0]:
                log("[ANALYSE ERROR] : Réponse Gemini sans texte.")
                return None
            raw = parts[0]["text"].strip()
            match = re.search(r'\{.*\}', raw, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
            else:
                clean = re.sub(r"^```json\s*|^```\s*|```$", "", raw, flags=re.MULTILINE).strip()
                data = json.loads(clean)
                
            if data.get("action") == "INSCRIRE":
                if client:
                    if not data.get("nom_animal") or data.get("nom_animal") in ["nom de l'animal", "Animal"]:
                        data["nom_animal"] = client.get("nom_animal")
                    if not data.get("nom_maitre") or data.get("nom_maitre") == "Inconnu":
                        data["nom_maitre"] = client.get("nom_maitre")
                    if not data.get("race") or data.get("race") in ["race", "Non précisée", "Inconnue", ""]:
                        data["race"] = client.get("race", data.get("race"))
                    if not data.get("telephone"):
                        data["telephone"] = client.get("tel") or (client.get("tels_clean") or [""])[0]

                # Détection explicite d'une catégorie/durée dans la phrase de Sandrine
                txt_low = (texte or "").lower()
                cat_explicite = bool(re.search(r'\bcat(?:égorie|\.)?\s*[abcd]\b|\b(?:30|90|120)\s*min\b|\b1h30\b|\b2h\b', txt_low))

                # Application prioritaire de CATEGORY_OVERRIDES + règles métier (ex: Falco -> Cat. B)
                nom_eff = data.get("nom_animal", "")
                race_eff = data.get("race", "")
                espece_eff = (client.get("espece", "Chien") if client else None) or data.get("espece", "Chien")
                cat_auto, dur_auto, src_auto = qualifier_categorie_animal(
                    nom_animal=nom_eff,
                    race=race_eff,
                    espece=espece_eff
                )
                if "Correction manuelle" in src_auto or not cat_explicite:
                    if "Correction manuelle" in src_auto:
                        data["categorie"] = cat_auto
                        data["duree_minutes"] = dur_auto
                    elif not data.get("categorie") or src_auto != "Catégorie par défaut":
                        data["categorie"] = cat_auto
                        data["duree_minutes"] = dur_auto
                    elif client and client.get("cat"):
                        data["categorie"] = client.get("cat", "B")

                cat_u = (data.get("categorie") or "B").upper()
                data["categorie"] = cat_u
                data["duree_minutes"] = _duree_par_cat(cat_u)

                if data.get("date_proposee"):
                    data["secteur"] = deduire_secteur_par_date(data["date_proposee"])

            elif data.get("action") == "CREER_CLIENT":
                if not data.get("categorie"):
                    espece_eff = (client.get("espece", "Chien") if client else None) or data.get("espece", "Chien")
                    cat_auto, _, _ = qualifier_categorie_animal(
                        nom_animal=data.get("nom_animal", ""),
                        race=data.get("race", ""),
                        espece=espece_eff
                    )
                    data["categorie"] = cat_auto
                    
            return data
    except Exception as e:
        log(f"[ANALYSE ERROR] : {e}")
    return None

def process_message(msg):
    chat_id = str(msg["chat"]["id"])
    date_du_jour = get_date_du_jour_fr()
    
    with TelegramTypingAction(chat_id, "typing"):
        with STATE_LOCK:
            if chat_id not in USER_STATES:
                USER_STATES[chat_id] = {"historique": [], "last_greeted_date": ""}
            if "historique" not in USER_STATES[chat_id]:
                USER_STATES[chat_id]["historique"] = []
            
        texte = ""
        is_voice = False
        if "text" in msg:
            texte = msg["text"].strip()
        elif "voice" in msg:
            is_voice = True
            texte = transcrire_audio(msg["voice"]["file_id"])
            if not texte:
                send_telegram_message(chat_id, "❌ Désolé Sandrine, je n'ai pas pu entendre. Peux-tu me le réenregistrer ?")
                return
            
        if not texte: return

        if texte.lower() in ["/reset", "reset", "/clear"]:
            with STATE_LOCK:
                USER_STATES[chat_id]["historique"] = []
            with PENDING_LOCK:
                for aid in [k for k, v in PENDING_ACTIONS.items() if v.get("chat_id") == chat_id]:
                    PENDING_ACTIONS.pop(aid, None)
            save_states()
            send_telegram_message(chat_id, "🔄 Mémoire de la conversation remise à zéro ! Que souhaites-tu faire ?")
            return
        
        # Salutation UNIQUEMENT si c'est la toute première interaction du jour
        salutation = ""
        need_save_greet = False
        with STATE_LOCK:
            if USER_STATES[chat_id].get("last_greeted_date") != date_du_jour:
                salutation = f"Bonjour Sandrine, nous sommes le **{date_du_jour}**. Que puis-je faire pour toi ? Je suis prêt à prendre des rendez-vous.\n\n"
                USER_STATES[chat_id]["last_greeted_date"] = date_du_jour
                need_save_greet = True
            hist_snapshot = list(USER_STATES[chat_id]["historique"])
        if need_save_greet:
            save_states()
            
        # Détection client dans le texte courant ou dans l'historique récent
        client_rec = trouver_client_dans_base(texte)
        if not client_rec:
            for h in reversed(hist_snapshot[-4:]):
                client_rec = trouver_client_dans_base(h.get("text", ""))
                if client_rec: break
                
        analyse = traiter_instruction_avec_memoire(texte, hist_snapshot, client_rec)
        
        # Historique de dialogue
        _append_history(chat_id, "user", texte, save=True)
        
        # Préfixe si message vocal pour afficher ce qui a été compris
        vocal_tag = f"🎙️ _« {texte} »_\n\n" if is_voice else ""
        
        if not analyse:
            rep_fail = "Je n'ai pas bien saisi Sandrine. Peux-tu me redire ce que tu souhaites ?"
            USER_STATES[chat_id]["historique"].append({"role": "assistant", "text": rep_fail})
            save_states()
            send_telegram_message(chat_id, f"{salutation}{vocal_tag}🤔 {rep_fail}")
            return
            
        action = analyse.get("action", "REPONDRE")
        
        # 1. Action : Répondre à une question
        if action == "REPONDRE":
            rep = analyse.get("message_reponse", "Voici ce que j'ai trouvé pour toi.")
            USER_STATES[chat_id]["historique"].append({"role": "assistant", "text": rep})
            save_states()
            send_telegram_message(chat_id, f"{salutation}{vocal_tag}💬 {rep}")
            return
            
        # 2. Action : Inscrire directement dans l'agenda
        if action == "INSCRIRE":
            candidats = trouver_clients_candidats(texte)
            nom_a_analyse = (analyse.get("nom_animal") or "").strip().lower()
            nom_m_analyse = (analyse.get("nom_maitre") or "").strip().lower()
            deja_desambigue = any(
                (c.get("nom_animal") or "").strip().lower() == nom_a_analyse
                and (not nom_m_analyse or nom_m_analyse in ["inconnu", "non précisé", "client"] or (c.get("nom_maitre") or "").strip().lower() == nom_m_analyse)
                for c in candidats
            )
            if len(candidats) > 1 and not deja_desambigue:
                liste_txt = "\n".join(
                    f"• *{c.get('nom_animal')}* ({c.get('race', '?')} - Cat. {c.get('cat', 'B')}) — *{c.get('nom_maitre')}* (`{c.get('tel') or 'sans tél'}`)"
                    for c in candidats[:5]
                )
                msg_ambig = (
                    f"{salutation}{vocal_tag}⚠️ *Plusieurs fiches correspondent dans la base :*\n\n"
                    f"{liste_txt}\n\n"
                    f"👉 *Lequel est-ce ?* Précise-moi le **nom de famille**, le **prénom de l'animal** ou le **numéro de téléphone** avant que j'inscrive."
                )
                USER_STATES[chat_id]["historique"].append({"role": "assistant", "text": msg_ambig})
                save_states()
                send_telegram_message(chat_id, msg_ambig)
                return

            animal = analyse.get("nom_animal", "Toilettage")
            race = analyse.get("race", "")
            cat = analyse.get("categorie", "B")
            dur = analyse.get("duree_minutes", 60)
            date_p = analyse.get("date_proposee", "")
            h = analyse.get("heure_debut", "09:00")
            sec = analyse.get("secteur", "Urrugne")
            maitre = analyse.get("nom_maitre", "")
            rep_phrase = analyse.get("message_reponse", "C'est noté.")

            send_telegram_message(chat_id, "📅 _Inscription immédiate dans ton agenda Google CANINS MOBILE..._")
            analyse["source"] = "telegram"
            res_gcal = inscrire_dans_google_calendar(analyse)

            if not res_gcal.get("ok"):
                motif = res_gcal.get("message", "Créneau déjà occupé ou erreur Google Agenda.")
                d_alt, h_alt, _ = trouver_premier_creneau_disponible(sec, dur, cat)
                alt_txt = f"\n\n💡 *Prochain créneau libre réel ({sec}) :* *{d_alt}* à *{h_alt}*" if d_alt and h_alt else ""
                msg_err = (
                    f"{salutation}{vocal_tag}❌ *IMPOSSIBLE D'INSCRIRE CE RENDEZ-VOUS DANS GOOGLE AGENDA !*\n\n"
                    f"🐾 *Animal* : *{animal}* | 📅 *{date_p}* à *{h}*\n"
                    f"⚠️ *Motif* : {motif}{alt_txt}\n\n"
                    f"👉 Aucune modification n'a été faite dans ton Google Agenda."
                )
                USER_STATES[chat_id]["historique"].append({"role": "assistant", "text": f"Échec inscription pour {animal} le {date_p} à {h} : {motif}"})
                save_states()
                send_telegram_message(chat_id, msg_err)
                return

            status_agenda = "🎉 *👉 Inscrit automatiquement dans ton Google Agenda CANINS MOBILE !*"

            maitre_str = f"\n👤 *Client* : {maitre}" if maitre and maitre != "Inconnu" else ""
            race_str = f" ({race})" if race and race not in ["race", "Inconnue", "Non précisée"] else ""

            msg_conf = f"""{salutation}{vocal_tag}✅ *RENDEZ-VOUS ENREGISTRÉ DANS TON AGENDA !*

🐾 *Animal* : *{animal}*{race_str}{maitre_str}
⏱️ *Catégorie* : `Cat. {cat}` ({dur} min)
📅 *Date* : *{date_p}*
⏰ *Heure* : *{h}*
🚐 *Secteur* : *{sec}*

💬 « _{rep_phrase}_ »

{status_agenda}"""

            USER_STATES[chat_id]["historique"].append({"role": "assistant", "text": f"Rendez-vous inscrit pour {animal} le {date_p} à {h}"})
            save_states()
            send_telegram_message(chat_id, msg_conf)
            return

        # 3. Actions critiques avec bouton de confirmation 1-clic (DEPLACER / ANNULER / CORRIGER_CATEGORIE / CREER_CLIENT)
        if action in ["DEPLACER", "ANNULER", "CORRIGER_CATEGORIE", "CREER_CLIENT"]:
            import uuid
            act_id = uuid.uuid4().hex[:10]
            with PENDING_LOCK:
                PENDING_ACTIONS[act_id] = {"chat_id": chat_id, "analyse": analyse}

            if action == "DEPLACER":
                resume = (
                    f"🔄 *CONFIRMATION DE DÉPLACEMENT*\n\n"
                    f"🐾 *Animal* : *{analyse.get('nom_animal', '?')}*\n"
                    f"📅 *Ancienne date* : `{analyse.get('old_date', '?')}`\n"
                    f"➡️ *Nouveau créneau* : *{analyse.get('new_date', '?')}* à *{analyse.get('new_heure', '?')}*\n\n"
                    f"Je fais ce changement dans Google Agenda ?"
                )
            elif action == "ANNULER":
                resume = (
                    f"🗑️ *CONFIRMATION D'ANNULATION*\n\n"
                    f"🐾 *Animal* : *{analyse.get('nom_animal', '?')}*\n"
                    f"📅 *Date* : `{analyse.get('date', '?')}`\n\n"
                    f"Je supprime ce rendez-vous de Google Agenda ?"
                )
            elif action == "CREER_CLIENT":
                cat_c = (analyse.get("categorie") or "B").upper()
                resume = (
                    f"👤 *CRÉATION DE FICHE CLIENT*\n\n"
                    f"👤 *Maître* : *{analyse.get('nom_maitre', '?')}*\n"
                    f"🐾 *Animal* : *{analyse.get('nom_animal', '?')}* ({analyse.get('race', 'Non précisée')})\n"
                    f"⏱️ *Catégorie* : `Cat. {cat_c}` ({_duree_par_cat(cat_c)} min)\n"
                    f"📞 *Téléphone* : `{analyse.get('telephone', 'Non précisé')}`\n"
                    f"📍 *Secteur* : *{analyse.get('secteur', 'Urrugne')}*\n\n"
                    f"J'enregistre ce client dans la base et le Google Sheet ?"
                )
            else:
                cat_new = (analyse.get("categorie") or "B").upper()
                resume = (
                    f"🏷️ *CONFIRMATION DE CATÉGORIE*\n\n"
                    f"🐾 *Animal* : *{analyse.get('nom_animal', '?')}*\n"
                    f"⏱️ *Nouvelle catégorie* : `Cat. {cat_new}` ({_duree_par_cat(cat_new)} min)\n\n"
                    f"J'enregistre cette catégorie définitivement dans la base ?"
                )

            kb = {
                "inline_keyboard": [[
                    {"text": "✅ Oui, confirmer", "callback_data": f"confirm:{act_id}"},
                    {"text": "❌ Non, annuler", "callback_data": f"cancel:{act_id}"}
                ]]
            }
            short_hist = {
                "DEPLACER": f"Proposition de déplacement pour {analyse.get('nom_animal', '?')} ({analyse.get('old_date', '?')} -> {analyse.get('new_date', '?')} à {analyse.get('new_heure', '?')}) en attente de confirmation.",
                "ANNULER": f"Proposition d'annulation pour {analyse.get('nom_animal', '?')} le {analyse.get('date', '?')} en attente de confirmation.",
                "CORRIGER_CATEGORIE": f"Proposition de correction de catégorie pour {analyse.get('nom_animal', '?')} -> Cat. {(analyse.get('categorie') or 'B').upper()} en attente de confirmation.",
                "CREER_CLIENT": f"Proposition de création de fiche client pour {analyse.get('nom_maitre', '?')} / {analyse.get('nom_animal', '?')} en attente de confirmation.",
            }
            _append_history(chat_id, "assistant", short_hist[action])
            send_telegram_message(chat_id, f"{salutation}{vocal_tag}{resume}", reply_markup=kb)
            return


def _demi_journees_avec_demi_heure(occupied: list) -> tuple:
    """Retourne (has_half_matin, has_half_aprem) indiquant si une demi-heure (:30) est déjà ouverte."""
    has_half_matin = any(
        (occ_s < 780 and occ_e > 540) and ((occ_s % 60 == 30) or (occ_e % 60 == 30))
        for occ_s, occ_e in occupied
    )
    has_half_aprem = any(
        (occ_s < 1080 and occ_e > 840) and ((occ_s % 60 == 30) or (occ_e % 60 == 30))
        for occ_s, occ_e in occupied
    )
    return has_half_matin, has_half_aprem


def obtenir_tous_les_creneaux_disponibles(secteur: str, duree_minutes: int, cat: str = 'B', max_jours: int = 14) -> list:
    """Calcule tous les créneaux réels disponibles par jour pour l'affichage calendrier."""
    tz = _get_paris_tz()
    now_paris = datetime.now(tz)
    live_events = obtenir_evenements_google_calendar_direct()

    if live_events is None:
        log("[CALENDAR UNAVAILABLE] Impossible de lister les créneaux sans Google Agenda en direct.")
        return None

    appts = _expand_live_events_to_appts(live_events, tz)

    valid_weekdays = [1, 2, 5] if "urrugne" in (secteur or "").lower() else [3, 4]
    cur_date = now_paris.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    end_date = cur_date + timedelta(days=95)
    now_min = now_paris.hour * 60 + now_paris.minute

    resultats = []
    jours_courts = ["Lun.", "Mar.", "Mer.", "Jeu.", "Ven.", "Sam.", "Dim."]
    mois_courts = ["", "Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]

    while cur_date <= end_date and len(resultats) < max_jours:
        if cur_date.weekday() in valid_weekdays:
            date_str = cur_date.strftime("%Y-%m-%d")
            day_appts = [a for a in appts if a.get("date") == date_str]

            # Quotas journaliers
            cat_d_count = sum(1 for a in day_appts if "cat. d" in a.get("description", "").lower() or a.get("duration", 0) >= 120)
            cat_c_count = sum(1 for a in day_appts if "cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90)

            if not (cat == "D" and cat_d_count >= 1) and not (cat == "C" and cat_c_count >= 2):
                cat_c_matin = sum(1 for a in day_appts if ("cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90) and _parse_hour_safe(a.get("time")) < 13)
                cat_c_aprem = sum(1 for a in day_appts if ("cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90) and _parse_hour_safe(a.get("time")) >= 13)

                occupied = []
                for a in day_appts:
                    try:
                        h, m = map(int, a.get("time", "09:00:00")[:5].split(":"))
                        dur = a.get("duration", 60)
                        occupied.append((h * 60 + m, h * 60 + m + dur))
                    except Exception:
                        pass
                occupied.sort()
                has_half_matin, has_half_aprem = _demi_journees_avec_demi_heure(occupied)

                creneaux_jour = []
                for s in [540, 570, 600, 630, 660, 690, 720, 750, 840, 870, 900, 930, 960, 990, 1020, 1050]:
                    if cur_date.date() == now_paris.date() and s <= now_min + 30:
                        continue
                    e = s + duree_minutes
                    is_matin = (s >= 540 and e <= 780)
                    is_aprem = (s >= 840 and e <= 1080)
                    if not (is_matin or is_aprem):
                        continue
                    if s % 60 != 0 and ((is_matin and not has_half_matin) or (is_aprem and not has_half_aprem)):
                        continue
                    if cat == "C":
                        if is_matin and cat_c_matin >= 1:
                            continue
                        if is_aprem and cat_c_aprem >= 1:
                            continue

                    overlap = any(not (e <= occ_s or s >= occ_e) for occ_s, occ_e in occupied)
                    if not overlap:
                        h_val = s // 60
                        m_val = s % 60
                        periode = "Matin" if is_matin else "Après-midi"
                        creneaux_jour.append({
                            "heure": f"{h_val:02d}:{m_val:02d}",
                            "periode": periode
                        })

                if creneaux_jour:
                    j_court = jours_courts[cur_date.weekday()]
                    m_court = mois_courts[cur_date.month]
                    badge_date = f"{j_court} {cur_date.day} {m_court}"
                    resultats.append({
                        "date": date_str,
                        "badge_date": badge_date,
                        "date_fr": date_vers_texte_fr(cur_date),
                        "creneaux": creneaux_jour
                    })

        cur_date += timedelta(days=1)
    return resultats


class WebhookHTTPHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, obj: dict):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _check_pro_pin(self) -> bool:
        pin = (self.headers.get("X-Pro-Pin") or "").strip()
        if pin != PRO_PIN:
            self._send_json(401, {"status": "error", "message": "Code PIN incorrect."})
            return False
        return True

    def _check_pro_pin_or_query(self, qs: dict) -> bool:
        pin = (self.headers.get("X-Pro-Pin") or (qs.get("pin", [""])[0] if qs else "") or "").strip()
        if pin != PRO_PIN:
            self._send_json(401, {"status": "error", "message": "Code PIN incorrect."})
            return False
        return True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path_only = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path_only == "/health":
            with CLIENTS_LOCK:
                nb_clients = len(CLIENTS_DB)
                nb_ov = len(CATEGORY_OVERRIDES)
            with PENDING_LOCK:
                nb_pend = len(PENDING_ACTIONS)
            self._send_json(200, {
                "status": "ok",
                "clients_db": nb_clients,
                "category_overrides": nb_ov,
                "pending_actions": nb_pend
            })
            return

        if path_only == "/logs":
            if not self._check_pro_pin_or_query(qs):
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            log_text = "\n".join(LOG_BUFFER) if LOG_BUFFER else "No logs yet recorded."
            self.wfile.write(log_text.encode("utf-8"))
            return

        if path_only in ["/pro", "/app"]:
            if os.path.exists(PRO_HTML_PATH):
                try:
                    with open(PRO_HTML_PATH, "r", encoding="utf-8") as f:
                        html_pro = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_pro.encode("utf-8"))
                    return
                except Exception as e_pro:
                    log(f"[PRO HTML ERROR] : {e_pro}")

        if path_only == "/api/pro/clients":
            if not self._check_pro_pin():
                return
            import unicodedata
            def _n_pro(s):
                return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(ch) != "Mn")
            q_raw = (qs.get("q", [""])[0] or "").strip()
            q_norm = _n_pro(q_raw)
            q_digits = re.sub(r"\D", "", q_raw)
            with CLIENTS_LOCK:
                clients_snapshot = list(CLIENTS_DB)
            if not q_norm:
                matches = list(reversed(clients_snapshot))[:50]
            else:
                matches = []
                is_phone_only = bool(q_digits) and re.fullmatch(r"[\d\s.\-+()]+", q_raw or "") is not None
                for c in reversed(clients_snapshot):
                    hay = " ".join([
                        _n_pro(c.get("nom_animal", "")),
                        _n_pro(c.get("nom_maitre", "")),
                        _n_pro(c.get("race", "")),
                        _n_pro(c.get("secteur", "")),
                        _n_pro(c.get("id", "")),
                    ])
                    tels_list = [re.sub(r"\D", "", c.get("tel", ""))] + [re.sub(r"\D", "", t) for t in c.get("tels_clean", [])]
                    tel_match = (len(q_digits) >= 3 or (is_phone_only and len(q_digits) >= 2)) and any(q_digits in t for t in tels_list if t)
                    if q_norm in hay or tel_match:
                        matches.append(c)
            self._send_json(200, {
                "status": "success",
                "total": len(clients_snapshot),
                "count": len(matches),
                "clients": matches[:50]
            })
            return

        if path_only == "/api/pro/agenda":
            if not self._check_pro_pin():
                return
            live = obtenir_evenements_google_calendar_direct(jours=366)
            if live is None:
                self._send_json(503, {"status": "error", "message": "Google Agenda temporairement inaccessible."})
                return
            tz = _get_paris_tz()
            now_p = datetime.now(tz)
            start_day = now_p.date()
            end_day = start_day + timedelta(days=365)
            events_out = []
            for ev in live:
                st_iso = ev.get("start", "")
                end_iso = ev.get("end", "")
                if not st_iso:
                    continue
                try:
                    dt_s = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(tz)
                    dt_e = datetime.fromisoformat(end_iso.replace("Z", "+00:00")).astimezone(tz) if end_iso else (dt_s + timedelta(minutes=60))
                    if dt_e.date() < start_day or dt_s.date() > end_day:
                        continue
                    d_str = dt_s.strftime("%Y-%m-%d")
                    dur_m = max(15, int((dt_e - dt_s).total_seconds() // 60))
                    titre = (ev.get("title") or "RDV").strip()
                    desc = (ev.get("description") or "").strip()
                    events_out.append({
                        "id": ev.get("id", ""),
                        "date": d_str,
                        "date_fr": date_vers_texte_fr(dt_s),
                        "heure_debut": dt_s.strftime("%H:%M"),
                        "heure_fin": dt_e.strftime("%H:%M"),
                        "duree_minutes": dur_m,
                        "allDay": bool(ev.get("allDay", False)),
                        "title": titre,
                        "description": desc,
                        "telephone": _resoudre_telephone_evenement(titre, desc),
                        "secteur": deduire_secteur_par_date(d_str),
                        "calendar_name": ev.get("calendarName", "CANINS MOBILE")
                    })
                except Exception:
                    pass
            events_out.sort(key=lambda x: (x["date"], x["heure_debut"]))
            self._send_json(200, {"status": "success", "events": events_out})
            return

        if path_only == "/api/pro/historique":
            if not self._check_pro_pin():
                return
            limit_val = (qs.get("limit", ["80"])[0] or "80").strip()
            data = _get_apps_script({"action": "get_historique_rdv", "limit": limit_val}, timeout=15)
            if data.get("status") != "success":
                self._send_json(503, {"status": "error", "message": data.get("message", "Historique Google Sheets temporairement inaccessible.")})
                return
            self._send_json(200, {"status": "success", "historique": data.get("historique", [])})
            return

        # Affichage de la page web mobile de réservation en ligne
        if path_only in ["/", "/reserver", "/reservation"]:
            if os.path.exists(RESERVER_HTML_PATH):
                try:
                    with open(RESERVER_HTML_PATH, "r", encoding="utf-8") as f:
                        html_content = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_content.encode("utf-8"))
                    return
                except Exception as e_html:
                    log(f"[HTML SERVE ERROR] : {e_html}")

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("🚐 La Canin Mobile Telegram Webhook (Gemini 2.5 Flash Direct Locked) is LIVE and HEALTHY! 🐶✨".encode("utf-8"))

    def do_POST(self):
        try:
            path_only = urllib.parse.urlparse(self.path).path
            raw_len = self.headers.get("Content-Length", "0")
            try:
                content_length = int(raw_len)
            except ValueError:
                self._send_json(400, {"status": "error", "message": "Content-Length invalide."})
                return
            if content_length < 0 or content_length > 2_000_000:
                self._send_json(413, {"status": "error", "message": "Corps de requête trop volumineux."})
                return
            post_data = self.rfile.read(content_length)

            # Routes API Pro (Mini-App Sandrine)
            if path_only == "/api/pro/client/save":
                if not self._check_pro_pin():
                    return
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    nom_a = (payload.get("nom_animal") or "").strip()
                    if not nom_a:
                        self._send_json(400, {"status": "error", "message": "Le nom de l'animal est obligatoire."})
                        return
                    nom_m = (payload.get("nom_maitre") or "Non précisé").strip()
                    esp = (payload.get("espece") or "Chien").strip()
                    race = (payload.get("race") or "Non précisée").strip()
                    cat = (payload.get("cat") or payload.get("categorie") or "B").upper()
                    if cat not in ["A", "B", "C", "D"]:
                        cat = "B"
                    sec = (payload.get("secteur") or "Urrugne").strip()
                    tel = (payload.get("telephone") or payload.get("tel") or "").strip()
                    cid = (payload.get("id") or "").strip()

                    r_save = _post_apps_script({
                        "action": "save_client",
                        "id": cid,
                        "nom_maitre": nom_m,
                        "nom_animal": nom_a,
                        "espece": esp,
                        "race": race,
                        "cat": cat,
                        "telephone": tel,
                        "secteur": sec,
                    }, timeout=20)
                    if r_save.get("status") != "success":
                        http_code = r_save.get("http_status", 200)
                        self._send_json(http_code, {"status": "error", "message": r_save.get("message", "Erreur sauvegarde Google.")})
                        return

                    _post_apps_script({
                        "action": "update_category",
                        "nom_animal": nom_a,
                        "categorie": cat,
                        "race": race,
                        "nom_maitre": nom_m,
                    }, timeout=15)

                    import unicodedata
                    def _n_sv(s):
                        return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").strip().lower()) if unicodedata.category(ch) != "Mn")

                    saved_client = r_save.get("client") if isinstance(r_save.get("client"), dict) else {}
                    if cid:
                        saved_client["id"] = cid
                    saved_client.setdefault("nom_maitre", nom_m)
                    saved_client.setdefault("nom_animal", nom_a)
                    saved_client.setdefault("espece", esp)
                    saved_client.setdefault("race", race)
                    saved_client["cat"] = cat
                    saved_client["duree"] = {"A": "0h30", "B": "1h00", "C": "1h30", "D": "2h00"}.get(cat, "1h00")
                    saved_client["secteur"] = sec
                    saved_client["tel"] = tel
                    saved_client["tels_clean"] = [re.sub(r"\D", "", tel)] if tel else []

                    with CLIENTS_LOCK:
                        matched_idx = None
                        for idx, ex in enumerate(CLIENTS_DB):
                            if cid and ex.get("id") == cid:
                                matched_idx = idx
                                break
                            if _n_sv(ex.get("nom_animal", "")) == _n_sv(nom_a) and _n_sv(ex.get("nom_maitre", "")) == _n_sv(nom_m):
                                matched_idx = idx
                                break
                        if matched_idx is not None:
                            CLIENTS_DB[matched_idx].update(saved_client)
                            saved_client = CLIENTS_DB[matched_idx]
                        else:
                            CLIENTS_DB.append(saved_client)

                        k_ov = _n_sv(nom_a)
                        if k_ov:
                            CATEGORY_OVERRIDES[k_ov] = {
                                "nom_animal": nom_a,
                                "cat": cat,
                                "race": race,
                                "nom_maitre": nom_m,
                            }

                    contacts_sync = r_save.get("contacts_sync") if isinstance(r_save.get("contacts_sync"), dict) else {}
                    msg_out = r_save.get("message", "Fiche enregistrée !")
                    if contacts_sync.get("action") == "created":
                        msg_out = "Fiche enregistrée + ajoutée à Google Contacts !"

                    self._send_json(200, {
                        "status": "success",
                        "client": saved_client,
                        "contacts_sync": contacts_sync,
                        "message": msg_out
                    })
                except Exception as e_pro:
                    log(f"[PRO CLIENT SAVE ERROR] : {e_pro}")
                    self._send_json(500, {"status": "error", "message": str(e_pro)})
                return

            if path_only == "/api/pro/client/delete":
                if not self._check_pro_pin():
                    return
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    cid = (payload.get("id") or "").strip()
                    nom_a = (payload.get("nom_animal") or "").strip()
                    nom_m = (payload.get("nom_maitre") or "").strip()
                    if not cid and not nom_a:
                        self._send_json(400, {"status": "error", "message": "Identifiant ou nom d'animal requis."})
                        return

                    import unicodedata
                    def _n_del(s):
                        return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").strip().lower()) if unicodedata.category(ch) != "Mn")

                    removed_count = 0
                    with CLIENTS_LOCK:
                        new_db = []
                        for ex in CLIENTS_DB:
                            if cid:
                                is_match = (ex.get("id") == cid)
                            else:
                                is_match = bool(nom_a and nom_m and _n_del(ex.get("nom_animal", "")) == _n_del(nom_a) and _n_del(ex.get("nom_maitre", "")) == _n_del(nom_m))
                            if is_match:
                                removed_count += 1
                                continue
                            new_db.append(ex)
                        if removed_count > 0:
                            CLIENTS_DB[:] = new_db
                            _atomic_write_json(CLIENTS_PATH, CLIENTS_DB)

                    r_del = _post_apps_script({
                        "action": "delete_client",
                        "id": cid,
                        "nom_animal": nom_a,
                        "nom_maitre": nom_m,
                    }, timeout=15)
                    log(f"[PRO CLIENT DELETE] id={cid} animal={nom_a} local={removed_count} apps_script={r_del.get('status')}")
                    if r_del.get("http_status") == 502:
                        self._send_json(502, {"status": "error", "message": r_del.get("message", "Erreur Google Apps Script.")})
                        return
                    self._send_json(200, {
                        "status": "success",
                        "deleted_local": removed_count,
                        "deleted_sheet": bool(r_del.get("deleted", False)),
                        "message": f"Fiche supprimée ({nom_a or cid})."
                    })
                except Exception as e_pro:
                    log(f"[PRO CLIENT DELETE ERROR] : {e_pro}")
                    self._send_json(500, {"status": "error", "message": str(e_pro)})
                return

            if path_only == "/api/pro/rdv/creer":
                if not self._check_pro_pin():
                    return
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    nom_a = (payload.get("nom_animal") or "").strip()
                    date_p = (payload.get("date_proposee") or "").strip()
                    heure = (payload.get("heure_debut") or "").strip()
                    if not nom_a or not date_p or not heure:
                        self._send_json(400, {"status": "error", "message": "Animal, date et heure sont obligatoires."})
                        return
                    nom_m = (payload.get("nom_maitre") or "").strip()
                    race = (payload.get("race") or "").strip()
                    tel = (payload.get("telephone") or "").strip()
                    cat = (payload.get("categorie") or "B").upper()
                    dur = int(payload.get("duree_minutes") or _duree_par_cat(cat))
                    sec = (payload.get("secteur") or deduire_secteur_par_date(date_p)).strip()
                    envoyer_sms = bool(payload.get("envoyer_sms", True))

                    res_gcal = inscrire_dans_google_calendar({
                        "nom_animal": nom_a,
                        "nom_maitre": nom_m,
                        "race": race,
                        "telephone": tel,
                        "date_proposee": date_p,
                        "heure_debut": heure,
                        "categorie": cat,
                        "duree_minutes": dur,
                        "secteur": sec,
                        "source": "pro",
                    })
                    if not res_gcal.get("ok"):
                        self._send_json(200, {
                            "status": "error",
                            "message": res_gcal.get("message", "Créneau déjà occupé dans Google Agenda.")
                        })
                        return

                    if envoyer_sms and tel:
                        date_fr, heure_fr = _formater_date_heure_fr(date_p, heure)
                        lieu_exact = "Maison des Associations (Kixoenea)" if "urrugne" in sec.lower() else "À côté du Garage Renault"
                        sms_txt = (
                            f"Bonjour ! Votre RDV pour {nom_a} est confirmé le {date_fr or date_p} à {heure_fr or heure.replace(':', 'h')} "
                            f"({lieu_exact}, {sec}). Un contretemps ? Prévenir 24h avant en un clic libère la place pour un autre animal et nous permet de vous replacer sereinement : "
                            f"https://canin-mobile-bot.onrender.com/reserver#annuler — Sandrine, La Canin Mobile"
                        )
                        threading.Thread(target=envoyer_sms_macrodroid, args=(tel, sms_txt), daemon=True).start()

                    self._send_json(200, {
                        "status": "success",
                        "eventId": res_gcal.get("eventId", ""),
                        "message": "Rendez-vous inscrit dans Google Agenda !"
                    })
                except Exception as e_pro:
                    log(f"[PRO RDV CREER ERROR] : {e_pro}")
                    self._send_json(500, {"status": "error", "message": str(e_pro)})
                return

            if path_only == "/api/pro/rdv/deplacer":
                if not self._check_pro_pin():
                    return
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    new_date = (payload.get("new_date") or "").strip()
                    new_heure = (payload.get("new_heure") or "").strip()
                    if not new_date or not new_heure:
                        self._send_json(400, {"status": "error", "message": "Nouvelle date et heure requises."})
                        return
                    try:
                        start_dt = _parse_date_time_strict(new_date, new_heure)
                    except ValueError as ve:
                        self._send_json(400, {"status": "error", "message": str(ve)})
                        return
                    raw_dur = payload.get("duree_minutes")
                    if raw_dur is None or raw_dur == "":
                        dur = 60
                    else:
                        try:
                            if isinstance(raw_dur, bool):
                                raise ValueError("bool")
                            dur = int(raw_dur)
                        except (TypeError, ValueError):
                            self._send_json(400, {"status": "error", "message": "Durée invalide (entier entre 15 et 360 minutes requis)."})
                            return
                    if dur < 15 or dur > 360:
                        self._send_json(400, {"status": "error", "message": "Durée invalide (doit être comprise entre 15 et 360 minutes)."})
                        return
                    end_dt = start_dt + timedelta(minutes=dur)
                    tz_p = _get_paris_tz()
                    tel = (payload.get("telephone") or "").strip()
                    nom_a = (payload.get("nom_animal") or "").strip()
                    envoyer_sms = bool(payload.get("envoyer_sms", False))

                    r_mv = _post_apps_script({
                        "action": "move",
                        "source": "pro",
                        "eventId": payload.get("eventId", ""),
                        "nom_animal": nom_a,
                        "nom_maitre": payload.get("nom_maitre", ""),
                        "telephone": tel,
                        "old_date": payload.get("old_date", ""),
                        "new_start": start_dt.replace(tzinfo=tz_p).isoformat(),
                        "new_end": end_dt.replace(tzinfo=tz_p).isoformat(),
                    }, timeout=20)
                    log(f"[PRO DEPLACER] {nom_a} ({payload.get('old_date','')} -> {new_date} {new_heure}) -> {r_mv.get('status')}")
                    if r_mv.get("http_status") == 502:
                        self._send_json(502, {"status": "error", "message": r_mv.get("message", "Erreur Google Apps Script.")})
                        return
                    if r_mv.get("status") == "success" and envoyer_sms and tel:
                        date_fr, heure_fr = _formater_date_heure_fr(new_date, new_heure)
                        sec = deduire_secteur_par_date(new_date)
                        lieu_exact = "Maison des Associations (Kixoenea)" if "urrugne" in sec.lower() else "À côté du Garage Renault"
                        sms_mv = (
                            f"Bonjour ! Votre RDV pour {nom_a or 'votre animal'} a bien été déplacé au {date_fr or new_date} à {heure_fr or new_heure} "
                            f"({lieu_exact}, {sec}). À très vite ! Sandrine - La Canin Mobile"
                        )
                        threading.Thread(target=envoyer_sms_macrodroid, args=(tel, sms_mv), daemon=True).start()
                    self._send_json(200, r_mv)
                except Exception as e_pro:
                    log(f"[PRO RDV DEPLACER ERROR] : {e_pro}")
                    self._send_json(500, {"status": "error", "message": str(e_pro)})
                return

            if path_only == "/api/pro/rdv/annuler":
                if not self._check_pro_pin():
                    return
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    nom_a = (payload.get("nom_animal") or "").strip()
                    tel = (payload.get("telephone") or "").strip()
                    date_ev = (payload.get("date") or "").strip()
                    envoyer_sms = bool(payload.get("envoyer_sms", False))

                    r_del = _post_apps_script({
                        "action": "delete",
                        "source": "pro",
                        "eventId": payload.get("eventId", ""),
                        "nom_animal": nom_a,
                        "nom_maitre": payload.get("nom_maitre", ""),
                        "telephone": tel,
                        "date": date_ev,
                    }, timeout=20)
                    log(f"[PRO ANNULER] {nom_a} ({date_ev}) id={payload.get('eventId','')} -> {r_del.get('status')} | {r_del.get('message','')}")
                    if r_del.get("http_status") == 502:
                        self._send_json(502, {"status": "error", "message": r_del.get("message", "Erreur Google Apps Script.")})
                        return
                    if r_del.get("status") == "success" and envoyer_sms:
                        tel_sms = _extraire_mobile_fr(r_del.get("description", ""), tel)
                        if tel_sms:
                            date_fr, heure_fr = _formater_date_heure_fr(r_del.get("start") or date_ev)
                            sms_ann = _construire_sms_annulation(nom_a or "votre animal", date_fr, heure_fr)
                            threading.Thread(target=envoyer_sms_macrodroid, args=(tel_sms, sms_ann), daemon=True).start()
                    self._send_json(200, r_del)
                except Exception as e_pro:
                    log(f"[PRO RDV ANNULER ERROR] : {e_pro}")
                    self._send_json(500, {"status": "error", "message": str(e_pro)})
                return

            # Route API : Liste des créneaux pour le calendrier de réservation
            if path_only == "/api/creneaux_disponibles":
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    sec = payload.get("secteur", "Urrugne")
                    nom_a = payload.get("nom_animal", "Animal")
                    esp = payload.get("espece", "Chien")
                    race = payload.get("race", "Non précisée")
                    tel = payload.get("telephone", "").strip()

                    cat, dur, _ = qualifier_categorie_animal(nom_a, esp, race, tel)
                    dispos = obtenir_tous_les_creneaux_disponibles(sec, dur, cat, max_jours=10)
                    if dispos is None:
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(json.dumps({
                            "status": "error",
                            "message": "L'agenda Google est temporairement inaccessible. Merci de réessayer dans quelques secondes."
                        }, ensure_ascii=False).encode("utf-8"))
                        return

                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "success", "categorie": cat, "duree": dur, "jours": dispos}, ensure_ascii=False).encode("utf-8"))
                    return
                except Exception as e_cr:
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": str(e_cr)}).encode("utf-8"))
                    return

            # 1. Route API de réservation web directe (Attribution ferme et directe dans l'agenda)
            if path_only == "/api/reserver":
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    nom_a = payload.get("nom_animal", "Animal").strip()
                    nom_m = payload.get("nom_maitre", "Client").strip()
                    tel = payload.get("telephone", "").strip()
                    sec = payload.get("secteur", "Urrugne").strip()
                    esp = payload.get("espece", "Chien").strip()
                    race = payload.get("race", "Non précisée").strip()

                    log(f"[DEMANDE WEB FERME] {nom_a} ({nom_m} - {tel}) à {sec}")

                    # 1. Qualification automatique de la catégorie
                    cat, dur, cat_source = qualifier_categorie_animal(nom_a, esp, race, tel)

                    # 2. Choix du client ou premier créneau disponible
                    date_choisie = payload.get("date_choisie", "").strip()
                    heure_choisie = payload.get("heure_choisie", "").strip()
                    live_evs = None

                    if date_choisie or heure_choisie:
                        try:
                            dt_obj = _parse_date_time_strict(date_choisie, heure_choisie)
                        except ValueError as ve:
                            self._send_json(400, {"status": "error", "message": str(ve)})
                            return
                        date_str = date_choisie
                        heure_str = heure_choisie

                        # Validation métier stricte contre Google Agenda en direct
                        live_evs = obtenir_evenements_google_calendar_direct()
                        if live_evs is None:
                            self._send_json(503, {
                                "status": "error",
                                "message": "Impossible de vérifier l'agenda Google en direct. Merci de réessayer dans quelques secondes."
                            })
                            return

                        valid_weekdays = [1, 2, 5] if "urrugne" in sec.lower() else [3, 4]
                        if dt_obj.weekday() not in valid_weekdays:
                            self._send_json(200, {
                                "status": "error",
                                "message": "Ce créneau n'est plus disponible : le jour choisi ne correspond pas à la tournée de ce secteur."
                            })
                            return

                        s_min = dt_obj.hour * 60 + dt_obj.minute
                        e_min = s_min + dur
                        is_matin = (s_min >= 540 and e_min <= 780)
                        is_aprem = (s_min >= 840 and e_min <= 1080)
                        if not (is_matin or is_aprem):
                            self._send_json(200, {
                                "status": "error",
                                "message": "Ce créneau n'est plus disponible : hors horaires d'ouverture (09h-13h ou 14h-18h)."
                            })
                            return

                        tz_p = _get_paris_tz()
                        appts_day = [a for a in _expand_live_events_to_appts(live_evs, tz_p) if a.get("date") == date_str]
                        cat_d_cnt = sum(1 for a in appts_day if "cat. d" in a.get("description", "").lower() or a.get("duration", 0) >= 120)
                        cat_c_cnt = sum(1 for a in appts_day if "cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90)
                        cat_c_mat = sum(1 for a in appts_day if ("cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90) and _parse_hour_safe(a.get("time")) < 13)
                        cat_c_apr = sum(1 for a in appts_day if ("cat. c" in a.get("description", "").lower() or a.get("duration", 0) == 90) and _parse_hour_safe(a.get("time")) >= 13)

                        if (cat == "D" and cat_d_cnt >= 1) or (cat == "C" and (cat_c_cnt >= 2 or (is_matin and cat_c_mat >= 1) or (is_aprem and cat_c_apr >= 1))):
                            self._send_json(200, {
                                "status": "error",
                                "message": "Ce créneau n'est plus disponible (quota journalier atteint pour ce gabarit)."
                            })
                            return

                        excl_id = payload.get("existing_event_id", "") if payload.get("doublon_decision", "").strip() == "replace" else ""
                        occupied_res = []
                        for a in appts_day:
                            if excl_id and a.get("id") == excl_id:
                                continue
                            try:
                                ah, am = map(int, a.get("time", "09:00:00")[:5].split(":"))
                                occ_s = ah * 60 + am
                                occ_e = occ_s + int(a.get("duration", 60))
                                occupied_res.append((occ_s, occ_e))
                                if not (e_min <= occ_s or s_min >= occ_e):
                                    self._send_json(200, {
                                        "status": "error",
                                        "message": "Ce créneau n'est plus disponible (déjà réservé dans l'agenda)."
                                    })
                                    return
                            except Exception:
                                pass
                        has_half_matin, has_half_aprem = _demi_journees_avec_demi_heure(occupied_res)
                        if s_min % 60 != 0 and ((is_matin and not has_half_matin) or (is_aprem and not has_half_aprem)):
                            self._send_json(200, {
                                "status": "error",
                                "message": "Ce créneau en demi-heure n'est pas encore ouvert sur cette demi-journée."
                            })
                            return
                    else:
                        date_str, heure_str, dt_obj = trouver_premier_creneau_disponible(sec, dur, cat)
                        if not date_str:
                            self.send_response(503)
                            self.send_header("Content-Type", "application/json; charset=utf-8")
                            self.end_headers()
                            self.wfile.write(json.dumps({
                                "status": "error",
                                "message": "Agenda temporairement inaccessible ou aucun créneau disponible. Merci de réessayer dans quelques secondes."
                            }, ensure_ascii=False).encode("utf-8"))
                            return

                    date_fr_label = date_vers_texte_fr(dt_obj)
                    lieu_exact = "Maison des Associations (Kixoenea)" if "urrugne" in sec.lower() else "À côté du Garage Renault"

                    # 2bis. Vérification anti-doublon par animal / téléphone dans Google Agenda
                    doublon_decision = payload.get("doublon_decision", "").strip()
                    if not doublon_decision:
                        import unicodedata
                        def _norm(s):
                            return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(c) != "Mn")

                        nom_norm = _norm(nom_a).strip()
                        tel_digits = re.sub(r"\D", "", tel)
                        paris_tz = _get_paris_tz()
                        today_d = datetime.now(paris_tz).date()
                        if live_evs is None:
                            live_evs = obtenir_evenements_google_calendar_direct()
                        if live_evs is None:
                            self.send_response(503)
                            self.send_header("Content-Type", "application/json; charset=utf-8")
                            self.end_headers()
                            self.wfile.write(json.dumps({
                                "status": "error",
                                "message": "Impossible de vérifier l'agenda Google en direct. Merci de réessayer dans quelques secondes."
                            }, ensure_ascii=False).encode("utf-8"))
                            return

                        for lev in live_evs:
                            st_iso = lev.get("start", "")
                            if not st_iso:
                                continue
                            try:
                                dt_ev = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(paris_tz)
                            except Exception:
                                continue
                            if dt_ev.date() < today_d:
                                continue

                            ev_title_norm = _norm(lev.get("title", ""))
                            ev_desc_digits = re.sub(r"\D", "", lev.get("description", ""))
                            match_tel = len(tel_digits) >= 8 and tel_digits in ev_desc_digits
                            match_nom = (
                                len(nom_norm) >= 2
                                and nom_norm not in ["animal", "chien", "chat", "toilettage", "non precise"]
                                and bool(re.search(r"\b" + re.escape(nom_norm) + r"\b", ev_title_norm))
                            )
                            if match_tel or match_nom:
                                ev_date_str = dt_ev.strftime("%Y-%m-%d")
                                ev_heure_str = dt_ev.strftime("%Hh%M")
                                ev_date_fr = date_vers_texte_fr(dt_ev)
                                status_code_res = "conflict_same_day" if ev_date_str == date_str else "conflict_other_day"
                                resp_conflict = {
                                    "status": status_code_res,
                                    "existing_event_id": lev.get("id", ""),
                                    "existing_date": ev_date_str,
                                    "existing_date_fr": ev_date_fr,
                                    "existing_heure": ev_heure_str,
                                    "new_date_fr": date_fr_label,
                                    "new_heure": heure_str.replace(":", "h"),
                                    "nom_animal": nom_a
                                }
                                self.send_response(200)
                                self.send_header("Content-Type", "application/json; charset=utf-8")
                                self.end_headers()
                                self.wfile.write(json.dumps(resp_conflict, ensure_ascii=False).encode("utf-8"))
                                return

                    # 2ter. Si le client a choisi de DÉPLACER son rendez-vous existant vers le nouveau créneau
                    if doublon_decision == "replace":
                        try:
                            start_dt_new = _parse_date_time_strict(date_str, heure_str)
                        except ValueError as ve:
                            self._send_json(400, {"status": "error", "message": str(ve)})
                            return
                        end_dt_new = start_dt_new + timedelta(minutes=dur)
                        h_f = start_dt_new.strftime("%Hh%M")
                        end_h_f = end_dt_new.strftime("%Hh%M")
                        det = [x for x in [nom_m if nom_m not in ["Client", "Inconnu", "Non précisé"] else "", race if race not in ["Non précisée", "Chien", "Chat", ""] else ""] if x]
                        det_str = f" ({' - '.join(det)})" if det else ""
                        new_title_str = f"{h_f} à {end_h_f}\n{nom_a}{det_str}"

                        tz_p = _get_paris_tz()
                        move_payload = {
                            "action": "move",
                            "source": "web",
                            "eventId": payload.get("existing_event_id", ""),
                            "nom_animal": nom_a,
                            "nom_maitre": nom_m,
                            "telephone": tel,
                            "secteur": sec,
                            "old_date": payload.get("existing_date", ""),
                            "new_start": start_dt_new.replace(tzinfo=tz_p).isoformat(),
                            "new_end": end_dt_new.replace(tzinfo=tz_p).isoformat(),
                            "new_title": new_title_str
                        }
                        r_mv = _post_apps_script(move_payload, timeout=20)
                        if r_mv.get("status") == "success":
                            alert_mv = (
                                f"🔄 *RENDEZ-VOUS DÉPLACÉ PAR LE CLIENT*\n\n"
                                f"🐾 *Animal* : *{nom_a}* ({esp} - {race})\n"
                                f"📅 *Nouveau créneau* : *{date_fr_label}* à *{heure_str.replace(':', 'h')}*\n"
                                f"📍 *Lieu fixe* : *{lieu_exact}* ({sec})\n"
                                f"👤 *Propriétaire* : *{nom_m}*\n"
                                f"📞 *Téléphone* : `{tel}`\n\n"
                                f"✅ *Mis à jour automatiquement dans Google Agenda CANINS MOBILE !*"
                            )
                            for cid in ["6022976635", "8771111289"]:
                                send_telegram_message(cid, alert_mv)
                            sms_mv = (
                                f"Bonjour ! Votre RDV pour {nom_a} a bien été déplacé au {date_fr_label} à {heure_str.replace(':', 'h')} "
                                f"({lieu_exact}, {sec}). À très vite ! Sandrine - La Canin Mobile"
                            )
                            threading.Thread(target=envoyer_sms_macrodroid, args=(tel, sms_mv), daemon=True).start()
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json; charset=utf-8")
                            self.end_headers()
                            self.wfile.write(json.dumps({
                                "status": "success",
                                "date_confirmee": date_fr_label,
                                "heure_confirmee": heure_str.replace(":", "h"),
                                "lieu": lieu_exact,
                                "secteur": sec,
                                "nom_animal": nom_a,
                                "nom_maitre": nom_m
                            }, ensure_ascii=False).encode("utf-8"))
                            return
                        else:
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json; charset=utf-8")
                            self.end_headers()
                            self.wfile.write(json.dumps({"status": "error", "message": r_mv.get("message", "Impossible de déplacer le rendez-vous.")}, ensure_ascii=False).encode("utf-8"))
                            return

                    # 3. Préparation pour Google Calendar
                    booking_payload = {
                        "nom_animal": nom_a,
                        "nom_maitre": nom_m,
                        "telephone": tel,
                        "secteur": sec,
                        "date_proposee": date_str,
                        "heure_debut": heure_str,
                        "duree_minutes": dur,
                        "categorie": cat,
                        "race": race,
                        "espece": esp,
                        "location": lieu_exact,
                        "source": "web"
                    }

                    # Inscription en direct dans Google Calendar
                    res_gcal = inscrire_dans_google_calendar(booking_payload)
                    succes = bool(res_gcal.get("ok"))
                    if not succes:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(json.dumps({
                            "status": "error",
                            "message": res_gcal.get("message", "Ce créneau vient d'être pris dans l'agenda. Merci d'en choisir un autre.")
                        }, ensure_ascii=False).encode("utf-8"))
                        return

                    if tel:
                        sms_conf = (
                            f"Bonjour ! Votre RDV pour {nom_a} est confirmé le {date_fr_label} à {heure_str.replace(':', 'h')} "
                            f"({lieu_exact}, {sec}). Un contretemps ? Prévenir 24h avant en un clic libère la place pour un autre animal et nous permet de vous replacer sereinement : "
                            f"https://canin-mobile-bot.onrender.com/reserver#annuler — Sandrine, La Canin Mobile"
                        )
                        threading.Thread(target=envoyer_sms_macrodroid, args=(tel, sms_conf), daemon=True).start()

                    # 4. Notification Telegram instantanée à Sandrine & Bernadette (Google Agenda est la source unique de vérité)
                    alert = f"""✅ *NOUVEAU RENDEZ-VOUS FERME ATTRIBUÉ & CONFIRMÉ* !

🐾 *Animal* : *{nom_a}* ({esp} - {race})
⏱️ *Catégorie* : `Cat. {cat}` ({dur} min) — _{cat_source}_
📅 *Date* : *{date_fr_label}* à *{heure_str.replace(':', 'h')}*
📍 *Lieu fixe* : *{lieu_exact}* ({sec})
👤 *Propriétaire* : *{nom_m}*
📞 *Téléphone* : `{tel}`

🎉 👉 *Inscrit automatiquement dans ton Google Agenda CANINS MOBILE !*"""

                    for cid in ["6022976635", "8771111289"]:
                        send_telegram_message(cid, alert)

                    response_data = {
                        "status": "success",
                        "date_confirmee": date_fr_label,
                        "heure_confirmee": heure_str.replace(":", "h"),
                        "lieu": lieu_exact,
                        "secteur": sec,
                        "nom_animal": nom_a,
                        "nom_maitre": nom_m
                    }

                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(response_data).encode("utf-8"))
                    return
                except Exception as e_res:
                    log(f"[API RÉSERVATION ERROR] : {e_res}")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": str(e_res)}).encode("utf-8"))
                    return

            # 2. Route API d'annulation par courtoisie
            if path_only == "/api/annuler":
                try:
                    payload = json.loads(post_data.decode("utf-8"))
                    tel = payload.get("telephone", "").replace(" ", "").replace(".", "")
                    nom_a_raw = payload.get("nom_animal", "").strip()
                    nom_a = nom_a_raw.lower()

                    # 1. Suppression RÉELLE et directe dans Google Calendar via Apps Script
                    del_payload = {
                        "action": "delete",
                        "source": "web",
                        "nom_animal": nom_a,
                        "telephone": tel
                    }
                    r_del_json = _post_apps_script(del_payload, timeout=15)
                    log(f"[SUPPRESSION GOOGLE CALENDAR] Réponse : {r_del_json}")

                    gcal_deleted = r_del_json.get("status") == "success"

                    # 2. Suppression dans le suivi local
                    appts = load_all_appointments()
                    found = None
                    new_appts = []
                    for a in appts:
                        if a.get("date", "") >= "2026-11-24":
                            desc = a.get("description", "").replace(" ", "").replace(".", "").lower()
                            title = a.get("title", "").lower()
                            if (tel and len(tel) >= 8 and tel in desc) or (nom_a and nom_a in title):
                                found = a
                                continue
                        new_appts.append(a)

                    if gcal_deleted or found:
                        save_all_appointments(new_appts)
                        raw_title = (r_del_json.get("title") or (found.get("title") if found else "") or "").strip()
                        titre_affiche = raw_title.replace("\n", " ").strip() or (nom_a_raw if nom_a_raw else "Rendez-vous")

                        date_fr, heure_fr = _formater_date_heure_fr(r_del_json.get("start", ""))
                        if not date_fr and found:
                            date_fr, heure_fr = _formater_date_heure_fr(found.get("date", ""), found.get("time", ""))

                        date_affiche = date_fr or (found.get("date") if found else "date réservée")
                        heure_affiche = heure_fr or (found.get("time", "")[:5].replace(":", "h") if found else "")

                        nom_pour_sms = nom_a_raw
                        if not nom_pour_sms and raw_title:
                            ligne_nom = raw_title.split("\n")[-1].strip()
                            nom_pour_sms = ligne_nom.split("(")[0].strip() or titre_affiche

                        tel_sms = _extraire_mobile_fr(
                            tel,
                            r_del_json.get("description", ""),
                            found.get("description", "") if found else ""
                        )
                        sms_statut = "Non envoyé (pas de mobile 06/07)"
                        if tel_sms:
                            sms_annul = _construire_sms_annulation(nom_pour_sms, date_fr, heure_fr)
                            threading.Thread(target=envoyer_sms_macrodroid, args=(tel_sms, sms_annul), daemon=True).start()
                            sms_statut = f"SMS de confirmation envoyé vers {tel_sms}"

                        horodate = datetime.now(_get_paris_tz()).strftime("%d/%m/%Y à %Hh%M")
                        alert = f"""❌ *RENDEZ-VOUS ANNULÉ PAR LE CLIENT (Par courtoisie)*

🐾 *Rendez-vous libéré* : *{titre_affiche}*
📅 *Date* : *{date_affiche}* {heure_affiche}
🕒 *Horodatage* : {horodate}
🗑️ *Action* : Supprimé automatiquement de Google Agenda CANINS MOBILE !
📲 *Preuve SMS* : {sms_statut}

👉 *Ce créneau est de nouveau libre pour un autre animal sur le site !*"""
                        for cid in ["6022976635", "8771111289"]:
                            send_telegram_message(cid, alert)

                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"status": "success", "message": f"Votre rendez-vous pour {titre_affiche} a bien été annulé dans l'agenda. Merci d'avoir prévenu pour la bonne organisation de la journée de Sandrine."}).encode("utf-8"))
                        return
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"status": "not_found", "message": "Aucun rendez-vous trouvé avec ce numéro ou ce nom dans l'agenda."}).encode("utf-8"))
                        return
                except Exception as e_annul:
                    log(f"[API ANNULER ERROR] : {e_annul}")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": str(e_annul)}).encode("utf-8"))
                    return

            # 2. Route Webhook Telegram habituelle
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

            update = json.loads(post_data.decode("utf-8"))
            if "callback_query" in update:
                cq = update["callback_query"]
                threading.Thread(target=process_callback_query, args=(cq,), daemon=True).start()
            elif "message" in update:
                m = update["message"]
                m_type = "voice" if "voice" in m else ("text" if "text" in m else "other")
                log(f"Reçu message Telegram ({m_type}) de {m.get('chat', {}).get('id')}")
                threading.Thread(target=process_message, args=(m,), daemon=True).start()
        except Exception as e:
            log(f"Webhook POST Error: {e}")

def process_callback_query(cq: dict):
    """Exécute réellement l'action confirmée par Sandrine via le bouton inline Telegram."""
    cq_id = cq.get("id")
    data_str = cq.get("data", "")
    msg_obj = cq.get("message", {})
    chat_id = str(msg_obj.get("chat", {}).get("id", ""))
    message_id = msg_obj.get("message_id")

    try:
        requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/answerCallbackQuery", json={"callback_query_id": cq_id}, timeout=8)
    except Exception:
        pass

    if ":" not in data_str:
        return
    decision, act_id = data_str.split(":", 1)
    with PENDING_LOCK:
        pending = PENDING_ACTIONS.pop(act_id, None)

    def _edit_or_send(txt):
        if chat_id and message_id:
            try:
                r = requests.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageText",
                    json={"chat_id": chat_id, "message_id": message_id, "text": txt, "parse_mode": "Markdown"},
                    timeout=10
                )
                if r.status_code == 200:
                    return
            except Exception:
                pass
        if chat_id:
            send_telegram_message(chat_id, txt)

    if not pending:
        _edit_or_send("⏳ Cette demande a expiré (ou le serveur a redémarré). Redemande-moi simplement si besoin.")
        return

    if decision == "cancel":
        if chat_id:
            with STATE_LOCK:
                if chat_id not in USER_STATES:
                    USER_STATES[chat_id] = {"historique": [], "last_greeted_date": ""}
                USER_STATES[chat_id]["historique"] = [{
                    "role": "assistant",
                    "text": "[Action précédente annulée par Sandrine — traiter le prochain message comme une nouvelle demande indépendante]"
                }]
            save_states()
        _edit_or_send("🚫 Action annulée, rien n'a été modifié.")
        return

    analyse = pending.get("analyse", {})
    act = analyse.get("action")

    try:
        if act == "ANNULER":
            nom_a = (analyse.get("nom_animal") or "").strip()
            nom_m_ana = (analyse.get("nom_maitre") or "").strip()
            client_rec = _trouver_client_par_champs(nom_a, nom_m_ana)
            nom_m = nom_m_ana or ((client_rec.get("nom_maitre") if client_rec else "") or "").strip()
            tel_db = ""
            if client_rec:
                tel_db = client_rec.get("tel") or (client_rec.get("tels_clean") or [""])[0]

            payload = {
                "action": "delete",
                "source": "telegram",
                "nom_animal": nom_a,
                "nom_maitre": nom_m,
                "telephone": tel_db,
                "date": analyse.get("date", "")
            }
            resp = _post_apps_script(payload, timeout=20)
            if resp.get("status") == "success":
                tel_sms = _extraire_mobile_fr(resp.get("description", ""), tel_db)
                date_fr, heure_fr = _formater_date_heure_fr(resp.get("start") or analyse.get("date", ""))
                nom_a_sms = nom_a or ((client_rec.get("nom_animal") if client_rec else "") or "votre animal").strip()
                if tel_sms:
                    sms_txt = _construire_sms_annulation(nom_a_sms, date_fr, heure_fr)
                    threading.Thread(target=envoyer_sms_macrodroid, args=(tel_sms, sms_txt), daemon=True).start()
                    sms_info = f"\n📲 SMS de confirmation envoyé au client ({tel_sms})."
                else:
                    sms_info = "\nℹ️ Aucun mobile 06/07 trouvé pour envoyer le SMS client."
                if chat_id:
                    _append_history(chat_id, "assistant", f"Annulation effectuée pour {nom_a_sms}.")
                _edit_or_send(f"✅ *Annulation effectuée dans Google Agenda !*\n\n🗑️ {resp.get('message', '')}{sms_info}")
            else:
                _edit_or_send(f"⚠️ *Annulation non effectuée :* {resp.get('message', 'Rendez-vous introuvable')}")

        elif act == "DEPLACER":
            nom_a = (analyse.get("nom_animal") or "").strip()
            nom_m_ana = (analyse.get("nom_maitre") or "").strip()
            client_rec = _trouver_client_par_champs(nom_a, nom_m_ana)
            nom_m = nom_m_ana or ((client_rec.get("nom_maitre") if client_rec else "") or "").strip()
            tel_db = ""
            if client_rec:
                tel_db = client_rec.get("tel") or (client_rec.get("tels_clean") or [""])[0]

            new_date = (analyse.get("new_date") or "").strip()
            new_heure = (analyse.get("new_heure") or "09:00").strip()
            dur = int(analyse.get("duree_minutes") or 60)
            try:
                start_dt = _parse_date_time_strict(new_date, new_heure)
            except ValueError as ve:
                _edit_or_send(f"❌ *Date ou heure invalide :* {ve}")
                return
            end_dt = start_dt + timedelta(minutes=dur)
            tz_p = _get_paris_tz()
            payload = {
                "action": "move",
                "source": "telegram",
                "nom_animal": nom_a,
                "nom_maitre": nom_m,
                "telephone": tel_db,
                "old_date": analyse.get("old_date", ""),
                "new_start": start_dt.replace(tzinfo=tz_p).isoformat(),
                "new_end": end_dt.replace(tzinfo=tz_p).isoformat()
            }
            nouveau_nom = (analyse.get("nouveau_nom_animal") or "").strip()
            if nouveau_nom or client_rec:
                titre_nom = nouveau_nom or ((client_rec.get("nom_animal") if client_rec else "") or nom_a)
                race_c = (client_rec.get("race") if client_rec else "") or ""
                details = [x for x in [nom_m, race_c] if x and x not in ["Inconnu", "Non précisé", "Non précisée", "Client"]]
                details_str = f" ({' - '.join(details)})" if details else ""
                if titre_nom:
                    payload["new_title"] = f"{titre_nom}{details_str}"

            resp = _post_apps_script(payload, timeout=20)
            if resp.get("status") == "success":
                nom_affiche = nouveau_nom or nom_a
                if chat_id:
                    _append_history(chat_id, "assistant", f"Rendez-vous déplacé pour {nom_affiche} au {new_date} à {new_heure}.")
                _edit_or_send(f"✅ *Rendez-vous déplacé dans Google Agenda !*\n\n🐾 *{nom_affiche}* ➔ *{new_date}* à *{new_heure}*")
            else:
                if chat_id:
                    with STATE_LOCK:
                        if chat_id not in USER_STATES:
                            USER_STATES[chat_id] = {"historique": [], "last_greeted_date": ""}
                        USER_STATES[chat_id]["historique"] = [{
                            "role": "assistant",
                            "text": f"[Le déplacement précédent pour {nom_a or '?'} a échoué ({resp.get('message', 'introuvable')}). Ne plus relancer de déplacement sauf nouvelle demande explicite.]"
                        }]
                    save_states()
                _edit_or_send(f"❌ *Déplacement impossible :* {resp.get('message', 'Erreur inconnue')}")

        elif act == "CORRIGER_CATEGORIE":
            payload = {
                "action": "update_category",
                "nom_animal": analyse.get("nom_animal", ""),
                "categorie": (analyse.get("categorie") or "B").upper(),
                "race": analyse.get("race", ""),
                "nom_maitre": analyse.get("nom_maitre", "")
            }
            resp = _post_apps_script(payload, timeout=20)
            if resp.get("status") == "success":
                charger_overrides_categories(force=True)
                sheet_info = f"\n📊 [Ouvrir le tableau Google Sheet]({resp['sheet_url']})" if resp.get("sheet_url") else ""
                _edit_or_send(f"✅ *Catégorie enregistrée définitivement !*\n\n🏷️ {resp.get('message', '')}{sheet_info}")
            else:
                _edit_or_send(f"❌ *Erreur lors de la sauvegarde :* {resp.get('message', 'Erreur inconnue')}")

        elif act == "CREER_CLIENT":
            cat_c = (analyse.get("categorie") or "B").upper()
            payload = {
                "action": "save_client",
                "nom_maitre": analyse.get("nom_maitre", "Non précisé"),
                "nom_animal": analyse.get("nom_animal", ""),
                "espece": analyse.get("espece", "Chien"),
                "race": analyse.get("race", "Non précisée"),
                "cat": cat_c,
                "telephone": analyse.get("telephone", ""),
                "secteur": analyse.get("secteur", "Urrugne")
            }
            resp = _post_apps_script(payload, timeout=20)
            if resp.get("status") == "success":
                if isinstance(resp.get("client"), dict):
                    with CLIENTS_LOCK:
                        CLIENTS_DB.append(resp["client"])
                charger_overrides_categories(force=True)
                _append_history(chat_id, "assistant", f"Fiche client créée : {payload['nom_maitre']} / {payload['nom_animal']} (Cat. {payload['cat']}).")
                sheet_info = f"\n📊 [Ouvrir le tableau Google Sheet]({resp['sheet_url']})" if resp.get("sheet_url") else ""
                _edit_or_send(f"✅ *Nouveau client enregistré dans la base !*\n\n👤 {resp.get('message', '')}{sheet_info}")
                send_telegram_vcf(
                    chat_id,
                    payload["nom_maitre"],
                    payload["nom_animal"],
                    payload["race"],
                    payload["telephone"]
                )
            else:
                _edit_or_send(f"❌ *Erreur lors de la création :* {resp.get('message', 'Erreur inconnue')}")
    except Exception as e_cb:
        log(f"[CALLBACK ERROR] : {e_cb}")
        _edit_or_send(f"❌ *Erreur technique :* {e_cb}")


def detecter_chevauchements_live(live_events: list, now_paris: datetime = None) -> list:
    """Détecte tous les chevauchements réels (exacts ou partiels) sur les événements futurs."""
    tz = _get_paris_tz()
    ref_now = now_paris or datetime.now(tz)
    parsed = []
    for ev in (live_events or []):
        st_iso = ev.get("start", "")
        end_iso = ev.get("end", "")
        if not st_iso:
            continue
        try:
            dt_s = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(tz)
            dt_e = datetime.fromisoformat(end_iso.replace("Z", "+00:00")).astimezone(tz) if end_iso else (dt_s + timedelta(minutes=60))
            if dt_e <= ref_now:
                continue
            parsed.append({
                "id": ev.get("id") or f"{st_iso}|{ev.get('title', '')}",
                "start": dt_s,
                "end": dt_e,
                "title": (ev.get("title") or "Sans titre").replace("\n", " "),
            })
        except Exception:
            pass

    parsed.sort(key=lambda x: x["start"])
    chevauchements = []
    for i in range(len(parsed)):
        a = parsed[i]
        for j in range(i + 1, len(parsed)):
            b = parsed[j]
            if b["start"] >= a["end"]:
                break
            key = tuple(sorted([a["id"], b["id"]]))
            chevauchements.append({
                "key": key,
                "date": a["start"].strftime("%d/%m/%Y"),
                "a": f"{a['start'].strftime('%Hh%M')}-{a['end'].strftime('%Hh%M')} {a['title']}",
                "b": f"{b['start'].strftime('%Hh%M')}-{b['end'].strftime('%Hh%M')} {b['title']}",
            })
    return chevauchements


def watchdog_surveillance_boucle():
    """Robot Sentinelle intégré : surveille l'agenda Google toutes les 5 minutes et alerte si anomalie."""
    time.sleep(30) # Laisse le temps au serveur de démarrer
    while True:
        try:
            live = obtenir_evenements_google_calendar_direct()
            if not live:
                time.sleep(300)
                continue

            paris_tz = _get_paris_tz()
            now_paris = datetime.now(paris_tz)

            # Vérifier les chevauchements exacts ou partiels (sans spammer toutes les 5 min)
            chevauchements = detecter_chevauchements_live(live, now_paris)
            nouveaux_conflits = [c for c in chevauchements if c["key"] not in ALERTES_CONFLITS_ENVOYEES]
            if nouveaux_conflits:
                msg_d = "🚨 *SENTINELLE LA CANIN MOBILE - ALERTE CONFLIT DÉTECTÉ DANS L'AGENDA !*\n\n"
                for c in nouveaux_conflits:
                    msg_d += f"📅 *{c['date']}*\n• {c['a']}\n• {c['b']}\n\n"
                    ALERTES_CONFLITS_ENVOYEES.add(c["key"])
                msg_d += "👉 Intervention requise."
                for cid in ["6022976635", "8771111289"]:
                    send_telegram_message(cid, msg_d)

            # Envoi automatique des rappels J-1 à 18h00 (uniquement pour les RDV pris >= 2 jours à l'avance)
            if now_paris.hour == 18 and now_paris.minute < 15:
                demain = (now_paris + timedelta(days=1)).date()
                for ev in live:
                    ev_id = ev.get("id", "")
                    with RAPPEL_LOCK:
                        already_sent = not ev_id or ev_id in RAPPELS_ENVOYES
                    if already_sent:
                        continue
                    st_iso = ev.get("start", "")
                    cr_iso = ev.get("created", "")
                    if not st_iso:
                        continue
                    try:
                        dt_ev = datetime.fromisoformat(st_iso.replace("Z", "+00:00")).astimezone(paris_tz)
                        if dt_ev.date() != demain:
                            continue
                        if cr_iso:
                            dt_cr = datetime.fromisoformat(cr_iso.replace("Z", "+00:00")).astimezone(paris_tz)
                            if (dt_ev.date() - dt_cr.date()).days < 2:
                                continue # Pris la veille pour le lendemain -> pas de rappel inutile
                        desc = ev.get("description", "")
                        titre_clean = ev.get("title", "").replace("\n", " ")
                        tel_rappel = _extraire_mobile_fr(desc, _resoudre_telephone_evenement(titre_clean, desc))
                        if not tel_rappel:
                            continue
                        h_rap = dt_ev.strftime("%Hh%M")
                        msg_rap = (
                            f"Bonjour ! Sandrine (La Canin Mobile) vous attend demain à {h_rap} pour {titre_clean}. "
                            f"Un contretemps ? Un petit clic aujourd'hui libère ce créneau pour un autre animal et nous permet de vous replacer sereinement au plus près de vos disponibilités : "
                            f"https://canin-mobile-bot.onrender.com/reserver#annuler"
                        )
                        if envoyer_sms_macrodroid(tel_rappel, msg_rap):
                            with RAPPEL_LOCK:
                                RAPPELS_ENVOYES.add(ev_id)
                            _save_rappels_envoyes()
                    except Exception:
                        pass
        except Exception as e_wd:
            log(f"[WATCHDOG ERROR] : {e_wd}")

        time.sleep(300) # Re-contrôle toutes les 5 minutes

def run_server():
    charger_overrides_categories(force=True)
    server_address = ("", PORT)
    httpd = ThreadingHTTPServer(server_address, WebhookHTTPHandler)
    # Lancement du Robot Sentinelle en tâche de fond permanente
    t_wd = threading.Thread(target=watchdog_surveillance_boucle, daemon=True)
    t_wd.start()
    log("🛡️ Robot Sentinelle de surveillance démarré en tâche de fond (contrôle anti-collision toutes les 5 min).")
    log(f"🚐 SERVEUR WEBHOOK LA CANIN MOBILE (GEMINI 2.5 FLASH DIRECT LOCK) PRÊT SUR LE PORT {PORT}")
    httpd.serve_forever()

if __name__ == "__main__":
    run_server()
