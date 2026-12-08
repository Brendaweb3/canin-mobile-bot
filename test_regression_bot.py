import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import webhook_server as ws


class TestCaninBotRegression(unittest.TestCase):
    def setUp(self):
        self._orig_overrides = dict(ws.CATEGORY_OVERRIDES)

    def tearDown(self):
        ws.CATEGORY_OVERRIDES.clear()
        ws.CATEGORY_OVERRIDES.update(self._orig_overrides)

    def test_creneaux_ignores_stale_json_when_live_ok(self):
        tz = timezone(timedelta(hours=1))
        # Trouver le prochain vendredi à partir d'aujourd'hui (ou aujourd'hui si vendredi matin)
        now_p = datetime.now(tz)
        days_ahead = (4 - now_p.weekday()) % 7
        target_day = (now_p + timedelta(days=days_ahead)).date()
        # Si aujourd'hui est vendredi après 17h, tester le vendredi suivant
        if days_ahead == 0 and now_p.hour >= 17:
            target_day = target_day + timedelta(days=7)

        # Remplir toute la journée de 09h00 à 18h00 en Google Agenda réel
        full_day_events = [
            {
                "start": datetime(target_day.year, target_day.month, target_day.day, h, 0, tzinfo=tz).isoformat(),
                "end": datetime(target_day.year, target_day.month, target_day.day, h + 1, 0, tzinfo=tz).isoformat(),
                "title": f"Client {h}h",
                "description": ""
            }
            for h in range(9, 18)
        ]
        stale_json = [{"date": target_day.strftime("%Y-%m-%d"), "time": "09:00:00", "duration": 60, "description": "Fantôme"}]

        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=full_day_events), \
             patch.object(ws, "load_all_appointments", return_value=stale_json) as mock_load:
            jours = ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B", max_jours=5)
            mock_load.assert_not_called()
            dates_dispos = [j["date"] for j in jours]
            self.assertNotIn(target_day.strftime("%Y-%m-%d"), dates_dispos)

        # Même si live_events == [], ne pas charger appointments_to_sync.json
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "load_all_appointments", return_value=stale_json) as mock_load_empty:
            ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B", max_jours=2)
            mock_load_empty.assert_not_called()

    def test_inscrire_conflict_returns_error_and_no_false_success_telegram(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"status": "conflict", "message": "Créneau déjà pris par gutxi"}

        payload = {
            "nom_animal": "Taïko",
            "nom_maitre": "Dupont",
            "date_proposee": "2026-11-27",
            "heure_debut": "12:00",
            "duree_minutes": 60,
            "categorie": "B",
            "secteur": "Urrugne",
        }
        with patch.object(ws.requests, "post", return_value=mock_resp):
            res = ws.inscrire_dans_google_calendar(payload)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "conflict")

        # Vérifier que process_message n'envoie jamais ✅ en cas de conflit
        fake_msg = {"chat": {"id": 999999}, "text": "Inscris Taïko aujourd'hui à 12h"}
        fake_analyse = {
            "action": "INSCRIRE",
            "nom_animal": "Taïko",
            "nom_maitre": "Dupont",
            "race": "Bichon",
            "categorie": "B",
            "duree_minutes": 60,
            "date_proposee": "2026-11-27",
            "heure_debut": "12:00",
            "secteur": "Urrugne",
            "message_reponse": "C'est noté.",
        }
        sent_messages = []

        def capture_tg(cid, text, reply_markup=None):
            sent_messages.append(text)

        ws.USER_STATES["999999"] = {"historique": [], "last_greeted_date": ws.get_date_du_jour_fr()}
        with patch.object(ws, "traiter_instruction_avec_memoire", return_value=fake_analyse), \
             patch.object(ws, "trouver_clients_candidats", return_value=[]), \
             patch.object(ws, "inscrire_dans_google_calendar", return_value={"ok": False, "status": "conflict", "message": "Créneau déjà pris par gutxi"}), \
             patch.object(ws, "trouver_premier_creneau_disponible", return_value=("2026-12-01", "09:00", "Mardi 1 Décembre")), \
             patch.object(ws, "send_telegram_message", side_effect=capture_tg), \
             patch.object(ws, "save_states"):
            ws.process_message(fake_msg)

        joined = "\n".join(sent_messages)
        self.assertIn("IMPOSSIBLE D'INSCRIRE CE RENDEZ-VOUS", joined)
        self.assertIn("2026-12-01", joined)
        self.assertNotIn("RENDEZ-VOUS ENREGISTRÉ", joined)

    def test_category_override_applied_on_telegram_inscrire(self):
        ws.CATEGORY_OVERRIDES["falco"] = {
            "nom_animal": "Falco",
            "cat": "B",
            "race": "Berger Australien",
            "nom_maitre": "Martine",
        }
        gemini_json = json.dumps({
            "action": "INSCRIRE",
            "nom_animal": "Falco",
            "nom_maitre": "Martine",
            "race": "Berger Australien",
            "categorie": "D",
            "duree_minutes": 120,
            "date_proposee": "2026-12-05",
            "heure_debut": "16:00",
            "secteur": "Urrugne",
            "message_reponse": "C'est noté pour Falco.",
        })
        mock_gemini = MagicMock()
        mock_gemini.status_code = 200
        mock_gemini.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": gemini_json}]}}]
        }

        with patch.object(ws.requests, "post", return_value=mock_gemini):
            res = ws.traiter_instruction_avec_memoire(
                "Inscris Falco de Martine samedi 5 décembre à 16h",
                [],
                client={"nom_animal": "Falco", "nom_maitre": "Martine", "race": "Berger Australien", "cat": "D", "duree": "120 min", "secteur": "Urrugne"},
                live_events=[]
            )

        self.assertIsNotNone(res)
        self.assertEqual(res["categorie"], "B")
        self.assertEqual(res["duree_minutes"], 60)

    def test_live_prompt_uses_real_google_events_never_static_agenda(self):
        tz = timezone(timedelta(hours=1))
        now_p = datetime.now(tz)
        ev = [{
            "start": now_p.replace(hour=9, minute=0, second=0, microsecond=0).isoformat(),
            "end": now_p.replace(hour=10, minute=0, second=0, microsecond=0).isoformat(),
            "title": "Martine (Falco)",
        }]
        txt = ws.construire_planning_live_pour_ia(ev, nb_jours=3)
        self.assertIn("09h00-10h00 Martine (Falco)", txt)
        self.assertNotIn("Créneau Libre & Pause Déjeuner", txt)

        txt_err = ws.construire_planning_live_pour_ia(None, nb_jours=3)
        self.assertIn("TEMPORAIREMENT INACCESSIBLE", txt_err)

    def test_disambiguation_skipped_when_analyse_already_identifies_client(self):
        fake_msg = {"chat": {"id": 888888}, "text": "Inscris Falco de Martine demain à 10h"}
        candidats = [
            {"nom_animal": "Falco", "nom_maitre": "Martine", "race": "Berger Australien", "cat": "B", "tel": "0600000001"},
            {"nom_animal": "Falco", "nom_maitre": "Dupont", "race": "Labrador", "cat": "C", "tel": "0600000002"},
        ]
        fake_analyse = {
            "action": "INSCRIRE",
            "nom_animal": "Falco",
            "nom_maitre": "Martine",
            "race": "Berger Australien",
            "categorie": "B",
            "duree_minutes": 60,
            "date_proposee": "2026-12-05",
            "heure_debut": "10:00",
            "secteur": "Urrugne",
            "message_reponse": "C'est noté.",
        }
        sent_messages = []
        ws.USER_STATES["888888"] = {"historique": [], "last_greeted_date": ws.get_date_du_jour_fr()}

        with patch.object(ws, "traiter_instruction_avec_memoire", return_value=fake_analyse), \
             patch.object(ws, "trouver_clients_candidats", return_value=candidats), \
             patch.object(ws, "inscrire_dans_google_calendar", return_value={"ok": True, "status": "success", "eventId": "ev123"}), \
             patch.object(ws, "send_telegram_message", side_effect=lambda cid, t, reply_markup=None: sent_messages.append(t)), \
             patch.object(ws, "save_states"):
            ws.process_message(fake_msg)

        joined = "\n".join(sent_messages)
        self.assertNotIn("Plusieurs fiches correspondent", joined)
        self.assertIn("RENDEZ-VOUS ENREGISTRÉ", joined)

    def test_qualifier_categorie_animal_breed_rules(self):
        ws.CATEGORY_OVERRIDES.clear()
        with patch.object(ws, "charger_overrides_categories", return_value=ws.CATEGORY_OVERRIDES):
            cat_a, dur_a, _ = ws.qualifier_categorie_animal(nom_animal="TestMimi99", espece="Chien", race="Chihuahua")
            self.assertEqual((cat_a, dur_a), ("A", 30))

            cat_b, dur_b, _ = ws.qualifier_categorie_animal(nom_animal="TestRex99", espece="Chien", race="Golden Retriever")
            self.assertEqual((cat_b, dur_b), ("B", 60))

            cat_c, dur_c, _ = ws.qualifier_categorie_animal(nom_animal="TestNaya99", espece="Chien", race="Husky")
            self.assertEqual((cat_c, dur_c), ("C", 90))

            for r_b in ["Berger Australien", "Bearded Collie", "Berger Allemand", "Cocker", "Berger des Pyrénées", "Labrit", "Setter", "Chien d'eau Espagnol / Lagotto", "Épagneul Breton"]:
                cb, db_val, _ = ws.qualifier_categorie_animal(nom_animal="TestB99", espece="Chien", race=r_b)
                self.assertEqual((cb, db_val), ("B", 60), msg=r_b)

            c_bapl, d_bapl, _ = ws.qualifier_categorie_animal(nom_animal="TestBAPL99", espece="Chien", race="Berger Allemand Poils Longs")
            self.assertEqual((c_bapl, d_bapl), ("C", 90))

            for r_a in ["Labrador", "Braque"]:
                ca, da_val, _ = ws.qualifier_categorie_animal(nom_animal="TestA99", espece="Chien", race=r_a)
                self.assertEqual((ca, da_val), ("A", 30), msg=r_a)

            cat_d, dur_d, _ = ws.qualifier_categorie_animal(nom_animal="TestOurs99", espece="Chien", race="Terre-Neuve")
            self.assertEqual((cat_d, dur_d), ("D", 120))

            ws.CATEGORY_OVERRIDES["falco"] = {"nom_animal": "Falco", "cat": "B", "race": "Berger Australien", "nom_maitre": "Martine"}
            cat_ov, dur_ov, src_ov = ws.qualifier_categorie_animal(nom_animal="Falco", espece="Chien", race="Berger Australien")
            self.assertEqual((cat_ov, dur_ov), ("B", 60))
            self.assertIn("Correction manuelle", src_ov)

    def test_creneaux_returns_none_when_calendar_unreachable(self):
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=None), \
             patch.object(ws, "load_all_appointments") as mock_load:
            self.assertIsNone(ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B"))
            self.assertEqual(ws.trouver_premier_creneau_disponible("Urrugne", 60, "B"), (None, None, None))
            mock_load.assert_not_called()

    def test_api_reserver_never_confirms_on_calendar_conflict_or_outage(self):
        import io
        body = json.dumps({
            "nom_animal": "Taïko",
            "nom_maitre": "Lorenzo",
            "telephone": "0698799263",
            "secteur": "Urrugne",
            "espece": "Chien",
            "race": "Berger Australien",
            "date_choisie": "2026-11-27",
            "heure_choisie": "12:00",
        }).encode("utf-8")

        def _invoke_reserver():
            handler = object.__new__(ws.WebhookHTTPHandler)
            handler.path = "/api/reserver"
            handler.headers = {"Content-Length": str(len(body))}
            handler.rfile = io.BytesIO(body)
            handler.wfile = io.BytesIO()
            status_codes = []
            handler.send_response = lambda code: status_codes.append(code)
            handler.send_header = lambda k, v: None
            handler.end_headers = lambda: None
            handler.do_POST()
            resp_json = json.loads(handler.wfile.getvalue().decode("utf-8"))
            return status_codes[0], resp_json

        # Cas 1 : Google Agenda inaccessible -> HTTP 503 + status error (pas de crash NoneType)
        with patch.object(ws, "charger_overrides_categories", return_value={}), \
             patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=None):
            code, resp = _invoke_reserver()
            self.assertEqual(code, 503)
            self.assertEqual(resp["status"], "error")

        # Cas 2 : Conflit Google Calendar -> jamais status success, pas de SMS ni d'écriture locale
        with patch.object(ws, "charger_overrides_categories", return_value={}), \
             patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "inscrire_dans_google_calendar", return_value={"ok": False, "status": "conflict", "message": "Créneau déjà occupé"}), \
             patch.object(ws, "envoyer_sms_macrodroid") as mock_sms, \
             patch.object(ws, "save_all_appointments") as mock_save:
            code, resp = _invoke_reserver()
            self.assertEqual(code, 200)
            self.assertEqual(resp["status"], "error")
            mock_sms.assert_not_called()
            mock_save.assert_not_called()

    def test_inscrire_writes_phone_and_dst_aware_iso(self):
        captured = []

        def _fake_post(url, json=None, timeout=20):
            captured.append(json)
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"status": "success", "eventId": "ev_dst"}
            return r

        with patch.object(ws.requests, "post", side_effect=_fake_post):
            # Hiver (UTC+1)
            ws.inscrire_dans_google_calendar({
                "nom_animal": "Taïko",
                "nom_maitre": "Lorenzo",
                "telephone": "0698799263",
                "secteur": "Urrugne",
                "date_proposee": "2026-12-04",
                "heure_debut": "10:00",
                "duree_minutes": 60,
                "categorie": "B",
            })
            # Été (UTC+2)
            ws.inscrire_dans_google_calendar({
                "nom_animal": "Taïko",
                "nom_maitre": "Lorenzo",
                "telephone": "0698799263",
                "secteur": "Urrugne",
                "date_proposee": "2027-07-01",
                "heure_debut": "10:00",
                "duree_minutes": 60,
                "categorie": "B",
            })

        self.assertIn("0698799263", captured[0]["description"])
        self.assertTrue(captured[0]["start"].endswith("+01:00"))
        # Sur un OS avec ZoneInfo('Europe/Paris'), l'été doit être en +02:00
        tz_p = ws._get_paris_tz()
        if getattr(tz_p, "key", None) == "Europe/Paris":
            self.assertTrue(captured[1]["start"].endswith("+02:00"))

    def test_live_prompt_uses_saint_pee_never_cambo(self):
        txt = ws.construire_planning_live_pour_ia([], nb_jours=10)
        self.assertIn("Saint-Pée-sur-Nivelle", txt)
        self.assertNotIn("Cambo", txt)

    def test_watchdog_detects_partial_overlap(self):
        tz = timezone(timedelta(hours=1))
        now_p = datetime(2026, 11, 27, 8, 0, tzinfo=tz)
        overlapping_events = [
            {"id": "e1", "start": "2026-11-27T11:00:00+01:00", "end": "2026-11-27T12:30:00+01:00", "title": "Chien A"},
            {"id": "e2", "start": "2026-11-27T12:00:00+01:00", "end": "2026-11-27T13:00:00+01:00", "title": "Chien B"},
        ]
        conflits = ws.detecter_chevauchements_live(overlapping_events, now_p)
        self.assertEqual(len(conflits), 1)

        adjacent_events = [
            {"id": "e1", "start": "2026-11-27T11:00:00+01:00", "end": "2026-11-27T12:00:00+01:00", "title": "Chien A"},
            {"id": "e2", "start": "2026-11-27T12:00:00+01:00", "end": "2026-11-27T13:00:00+01:00", "title": "Chien B"},
        ]
        self.assertEqual(len(ws.detecter_chevauchements_live(adjacent_events, now_p)), 0)

    def test_obtenir_evenements_google_calendar_direct_builds_valid_url(self):
        called_urls = []

        def _fake_get(url, timeout=12):
            called_urls.append(url)
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"status": "success", "events": [{"id": "1"}]}
            return r

        with patch.object(ws.requests, "get", side_effect=_fake_get):
            evs = ws.obtenir_evenements_google_calendar_direct()
        self.assertEqual(evs, [{"id": "1"}])
        self.assertEqual(len(called_urls), 1)
        self.assertIn("start=", called_urls[0])
        self.assertIn("end=", called_urls[0])

        err_resp = MagicMock()
        err_resp.status_code = 500
        with patch.object(ws.requests, "get", return_value=err_resp):
            self.assertIsNone(ws.obtenir_evenements_google_calendar_direct())

    def test_no_undefined_symbols_in_webhook_server(self):
        import ast
        import builtins
        import os
        path = os.path.join(os.path.dirname(__file__), "webhook_server.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        defined = set(dir(builtins)) | {"__file__", "__name__"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    defined.add((a.asname or a.name).split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    defined.add(a.asname or a.name)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                defined.add(node.id)
            elif isinstance(node, ast.arg):
                defined.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                defined.add(node.name)
        undefined = [
            (node.lineno, node.id)
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in defined
        ]
        self.assertEqual(undefined, [])

    def test_berger_australien_clients_db_cleaned(self):
        import os
        db_path = os.path.join(os.path.dirname(__file__), "clients_db.json")
        with open(db_path, encoding="utf-8") as f:
            db = json.load(f)
        ba = [c for c in db if "australien" in (c.get("race") or "").lower()]
        self.assertEqual(len(ba), 21)
        by_id = {c["id"]: c for c in ba}
        self.assertEqual(by_id["CANIN-0302"]["cat"], "B")
        self.assertEqual(by_id["CANIN-0583"]["cat"], "B")
        self.assertEqual(by_id["CANIN-0254"]["cat"], "D")
        cats_b = [c for c in ba if c["cat"] == "B"]
        self.assertEqual(len(cats_b), 20)
        cats_c = [c for c in ba if c["cat"] == "C"]
        self.assertEqual(len(cats_c), 0)

        golden_single = [c for c in db if c.get("race") == "Golden Retriever"]
        self.assertTrue(len(golden_single) >= 24)
        self.assertEqual([c["id"] for c in golden_single if c.get("cat") != "B"], [])
        by_all_id = {c["id"]: c for c in db}
        for mid in ("CANIN-0176", "CANIN-0191", "CANIN-0238", "CANIN-0254", "CANIN-0290"):
            self.assertEqual(by_all_id[mid]["cat"], "D")

        bearded_single = [
            c for c in db
            if "bearded" in (c.get("race") or "").lower()
            and c["id"] not in ("CANIN-0254", "CANIN-0290")
        ]
        self.assertTrue(len(bearded_single) >= 32)
        self.assertEqual([c["id"] for c in bearded_single if c.get("cat") != "B"], [])
        self.assertEqual(by_all_id["CANIN-0174"]["cat"], "B")
        self.assertEqual(by_all_id["CANIN-0430"]["cat"], "B")
        self.assertEqual(by_all_id["CANIN-0282"]["cat"], "C")

    def test_qualifier_reads_live_clients_db_and_phone(self):
        orig_db = list(ws.CLIENTS_DB)
        try:
            ws.CATEGORY_OVERRIDES.clear()
            ws.CLIENTS_DB.append({
                "id": "CANIN-TEST-999",
                "nom_maitre": "ClientTestPro",
                "nom_animal": "ZorroTest999",
                "espece": "Chien",
                "race": "Yorkshire",
                "cat": "C",
                "duree": "1h30",
                "tel": "06 99 88 77 66",
                "tels_clean": ["0699887766"],
            })
            with patch.object(ws, "charger_overrides_categories", return_value=ws.CATEGORY_OVERRIDES):
                cat, dur, _ = ws.qualifier_categorie_animal("AnimalInconnuXYZ", "Chien", "Yorkshire", "0699887766")
                self.assertEqual((cat, dur), ("C", 90))
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_pro_api_requires_valid_pin_and_searches_clients(self):
        import io
        # Sans PIN -> 401
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = "/api/pro/clients?q=Taiko"
        h.headers = {}
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        h.do_GET()
        self.assertEqual(codes[0], 401)

        # Avec bon PIN -> 200 + résultats
        h2 = object.__new__(ws.WebhookHTTPHandler)
        h2.path = "/api/pro/clients?q=Taiko"
        h2.headers = {"X-Pro-Pin": ws.PRO_PIN}
        h2.wfile = io.BytesIO()
        codes2 = []
        h2.send_response = lambda c: codes2.append(c)
        h2.send_header = lambda k, v: None
        h2.end_headers = lambda: None
        h2.do_GET()
        self.assertEqual(codes2[0], 200)
        res = json.loads(h2.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["status"], "success")
        self.assertGreaterEqual(res["count"], 1)

    def test_pro_client_save_updates_memory_and_apps_script(self):
        import io
        orig_db = list(ws.CLIENTS_DB)
        try:
            body = json.dumps({
                "id": "CANIN-0275",
                "nom_maitre": "Lorenzo (Livreur)",
                "nom_animal": "Taiko",
                "espece": "Chien",
                "race": "Berger Australien",
                "cat": "C",
                "secteur": "Urrugne",
                "telephone": "06 98 79 92 63",
            }).encode("utf-8")
            h = object.__new__(ws.WebhookHTTPHandler)
            h.path = "/api/pro/client/save"
            h.headers = {"Content-Length": str(len(body)), "X-Pro-Pin": ws.PRO_PIN}
            h.rfile = io.BytesIO(body)
            h.wfile = io.BytesIO()
            codes = []
            h.send_response = lambda c: codes.append(c)
            h.send_header = lambda k, v: None
            h.end_headers = lambda: None

            mock_r = MagicMock()
            mock_r.json.return_value = {"status": "success", "message": "OK", "client": {"id": "CANIN-0275"}}
            with patch.object(ws.requests, "post", return_value=mock_r):
                h.do_POST()
            self.assertEqual(codes[0], 200)
            res = json.loads(h.wfile.getvalue().decode("utf-8"))
            self.assertEqual(res["status"], "success")
            self.assertEqual(ws.CATEGORY_OVERRIDES["taiko"]["cat"], "C")
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_pro_rdv_creer_refuses_conflict_and_sends_sms_only_on_ok(self):
        import io
        body = json.dumps({
            "nom_animal": "Taïko",
            "nom_maitre": "Lorenzo",
            "race": "Berger Australien",
            "telephone": "0698799263",
            "categorie": "C",
            "duree_minutes": 90,
            "date_proposee": "2026-12-04",
            "heure_debut": "10:00",
            "secteur": "Saint-Pée-sur-Nivelle",
            "envoyer_sms": True,
        }).encode("utf-8")

        def _call():
            h = object.__new__(ws.WebhookHTTPHandler)
            h.path = "/api/pro/rdv/creer"
            h.headers = {"Content-Length": str(len(body)), "X-Pro-Pin": ws.PRO_PIN}
            h.rfile = io.BytesIO(body)
            h.wfile = io.BytesIO()
            h.send_response = lambda c: None
            h.send_header = lambda k, v: None
            h.end_headers = lambda: None
            h.do_POST()
            return json.loads(h.wfile.getvalue().decode("utf-8"))

        with patch.object(ws, "inscrire_dans_google_calendar", return_value={"ok": False, "status": "conflict", "message": "Occupé"}), \
             patch.object(ws, "envoyer_sms_macrodroid") as mock_sms:
            r_err = _call()
            self.assertEqual(r_err["status"], "error")
            mock_sms.assert_not_called()

        with patch.object(ws, "inscrire_dans_google_calendar", return_value={"ok": True, "status": "success", "eventId": "ev_pro_1"}), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True) as mock_sms_ok:
            r_ok = _call()
            self.assertEqual(r_ok["status"], "success")
            import time
            time.sleep(0.05)
            mock_sms_ok.assert_called_once()

    def test_multiday_block_event_blocks_every_day_it_spans(self):
        tz = timezone(timedelta(hours=1))
        now_p = datetime.now(tz)
        # Trouver un prochain mardi
        days_ahead = (1 - now_p.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        tuesday = (now_p + timedelta(days=days_ahead)).date()
        # Événement de blocage sur 3 jours complets : mardi 00:00 -> vendredi 00:00
        block_ev = [{
            "id": "vac_1",
            "start": datetime(tuesday.year, tuesday.month, tuesday.day, 0, 0, tzinfo=tz).isoformat(),
            "end": (datetime(tuesday.year, tuesday.month, tuesday.day, 0, 0, tzinfo=tz) + timedelta(days=3)).isoformat(),
            "title": "ARRET TECHNIQUE",
            "description": "",
        }]
        expanded = ws._expand_live_events_to_appts(block_ev, tz)
        dates_expanded = {a["date"] for a in expanded}
        self.assertEqual(dates_expanded, {
            tuesday.strftime("%Y-%m-%d"),
            (tuesday + timedelta(days=1)).strftime("%Y-%m-%d"),
            (tuesday + timedelta(days=2)).strftime("%Y-%m-%d"),
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=block_ev):
            jours = ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B", max_jours=5)
            dispos_dates = {j["date"] for j in jours}
            for d_blk in dates_expanded:
                self.assertNotIn(d_blk, dispos_dates)

    def test_pro_agenda_includes_calendar_name(self):
        import io
        tz = timezone(timedelta(hours=1))
        tmr = (datetime.now(tz) + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
        fake_live = [{
            "id": "ev_manuel_1",
            "start": tmr.isoformat(),
            "end": (tmr + timedelta(hours=1)).isoformat(),
            "title": "MarilMarilyne",
            "description": "",
            "calendarName": "CANINS MANUEL",
        }]
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = "/api/pro/agenda"
        h.headers = {"X-Pro-Pin": ws.PRO_PIN}
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live):
            h.do_GET()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["events"][0]["calendar_name"], "CANINS MANUEL")

    def test_larria_has_mobile_and_landline(self):
        import os
        db_path = os.path.join(os.path.dirname(__file__), "clients_db.json")
        with open(db_path, encoding="utf-8") as f:
            db = json.load(f)
        larria = [c for c in db if c.get("id") == "CANIN-0388"][0]
        self.assertEqual(larria["tel"], "06 28 23 81 26")
        self.assertIn("0628238126", larria["tels_clean"])
        self.assertIn("0559201832", larria["tels_clean"])

    def test_pro_agenda_resolves_phone_from_clients_db_when_missing_in_calendar(self):
        import io
        tz = timezone(timedelta(hours=1))
        tmr = (datetime.now(tz) + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
        fake_live = [{
            "id": "ev_sorondo",
            "start": tmr.isoformat(),
            "end": (tmr + timedelta(hours=1)).isoformat(),
            "title": "10h00 Indy york Mme\nSorondo",
            "description": "`10h00` : Sorondo — Yorkshire (Cat. `B` - 1h00 strict) ➡️ Réf: `CANIN-0608`",
            "calendarName": "CANINS MOBILE",
        }]
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = "/api/pro/agenda"
        h.headers = {"X-Pro-Pin": ws.PRO_PIN}
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live):
            h.do_GET()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["events"][0]["telephone"].replace(" ", ""), "0678155798")

    def test_pro_rdv_annuler_calls_apps_script_delete(self):
        import io
        body = json.dumps({
            "eventId": "ev_del_1",
            "nom_animal": "Taïgo Shibainou",
            "telephone": "0612345678",
            "date": "2026-12-04",
            "envoyer_sms": False,
        }).encode("utf-8")
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = "/api/pro/rdv/annuler"
        h.headers = {"Content-Length": str(len(body)), "X-Pro-Pin": ws.PRO_PIN}
        h.rfile = io.BytesIO(body)
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None

        mock_r = MagicMock()
        mock_r.json.return_value = {"status": "success", "deleted_count": 1, "message": "Supprimé"}
        with patch.object(ws.requests, "post", return_value=mock_r) as mock_post:
            h.do_POST()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["status"], "success")
        sent_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["action"], "delete")
        self.assertEqual(sent_payload["eventId"], "ev_del_1")

    def _make_post_handler(self, path, payload_dict, pin=None):
        import io
        body = json.dumps(payload_dict).encode("utf-8")
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = path
        h.headers = {"Content-Length": str(len(body))}
        if pin is not None:
            h.headers["X-Pro-Pin"] = pin
        h.rfile = io.BytesIO(body)
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        return h, codes

    def _make_get_handler(self, path, pin=None):
        import io
        h = object.__new__(ws.WebhookHTTPHandler)
        h.path = path
        h.headers = {}
        if pin is not None:
            h.headers["X-Pro-Pin"] = pin
        h.wfile = io.BytesIO()
        codes = []
        h.send_response = lambda c: codes.append(c)
        h.send_header = lambda k, v: None
        h.end_headers = lambda: None
        return h, codes

    def test_static_js_html_reserver_and_pro(self):
        import os
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "reserver.html"), "r", encoding="utf-8") as f:
            res_html = f.read()
        with open(os.path.join(base, "pro.html"), "r", encoding="utf-8") as f:
            pro_html = f.read()

        self.assertNotIn("chargerCreneauxDisponibles", res_html)
        self.assertNotRegex(res_html, r"\bconfirm\(")
        self.assertIn("function esc(", res_html)

        self.assertNotIn("toISOString().slice(0, 10)", pro_html)
        self.assertNotRegex(pro_html, r"\bconfirm\(")
        self.assertNotRegex(pro_html, r"onclick='[^']*JSON")
        self.assertIn("function esc(", pro_html)

    def test_js_syntax_apps_script(self):
        import os, shutil, subprocess
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node non disponible")
        js_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Code_GoogleAppsScript_Complet.js")
        proc = subprocess.run([node_bin, "--check", js_path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_process_callback_query_creer_client_deplacer_annuler(self):
        with patch.object(ws.requests, "post") as mock_post, \
             patch.object(ws, "charger_overrides_categories"), \
             patch.object(ws, "send_telegram_vcf") as mock_vcf, \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "save_states"):

            mock_r_ok = MagicMock()
            mock_r_ok.status_code = 200
            mock_r_ok.json.return_value = {"status": "success", "message": "OK", "client": {"id": "C1", "nom_animal": "Rex"}}
            mock_post.return_value = mock_r_ok

            with ws.PENDING_LOCK:
                ws.PENDING_ACTIONS["act_cc"] = {
                    "chat_id": "123",
                    "analyse": {
                        "action": "CREER_CLIENT",
                        "nom_maitre": "Dupont",
                        "nom_animal": "Rex",
                        "race": "Labrador",
                        "categorie": "C",
                        "telephone": "0611223344",
                        "secteur": "Urrugne",
                    }
                }
            ws.process_callback_query({"id": "cq1", "data": "ok:act_cc", "message": {"chat": {"id": 123}, "message_id": 1}})
            mock_vcf.assert_called_once()

            with ws.PENDING_LOCK:
                ws.PENDING_ACTIONS["act_mv"] = {
                    "chat_id": "123",
                    "analyse": {
                        "action": "DEPLACER",
                        "nom_animal": "Rex",
                        "old_date": "2026-12-01",
                        "new_date": "2026-12-08",
                        "new_heure": "10:00",
                        "duree_minutes": 60,
                    }
                }
            ws.process_callback_query({"id": "cq2", "data": "ok:act_mv", "message": {"chat": {"id": 123}, "message_id": 2}})

            with ws.PENDING_LOCK:
                ws.PENDING_ACTIONS["act_del"] = {
                    "chat_id": "123",
                    "analyse": {
                        "action": "ANNULER",
                        "nom_animal": "Rex",
                        "date": "2026-12-08",
                    }
                }
            ws.process_callback_query({"id": "cq3", "data": "ok:act_del", "message": {"chat": {"id": 123}, "message_id": 3}})
            actions_sent = [c.kwargs["json"]["action"] for c in mock_post.call_args_list if isinstance(c.kwargs.get("json"), dict) and "action" in c.kwargs["json"]]
            self.assertIn("save_client", actions_sent)
            self.assertIn("move", actions_sent)
            self.assertIn("delete", actions_sent)

    def test_pro_rdv_deplacer_and_invalid_date(self):
        h_bad, codes_bad = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev1", "new_date": "2026-99-99", "new_heure": "10:00"
        }, pin=ws.PRO_PIN)
        h_bad.do_POST()
        self.assertEqual(codes_bad[0], 400)

        h_ok, codes_ok = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev1", "old_date": "2026-12-01", "new_date": "2026-12-08", "new_heure": "10:00", "duree_minutes": 60
        }, pin=ws.PRO_PIN)
        mock_r = MagicMock(status_code=200)
        mock_r.json.return_value = {"status": "success", "message": "Déplacé"}
        with patch.object(ws.requests, "post", return_value=mock_r):
            h_ok.do_POST()
        self.assertEqual(codes_ok[0], 200)
        self.assertEqual(json.loads(h_ok.wfile.getvalue().decode("utf-8"))["status"], "success")

    def test_api_annuler_and_creneaux_disponibles_http(self):
        h_ann, codes_ann = self._make_post_handler("/api/annuler", {"telephone": "0612345678", "nom_animal": "Rex"})
        mock_r = MagicMock(status_code=200)
        mock_r.json.return_value = {"status": "success", "title": "Rex", "start": "2026-12-08T10:00:00+01:00", "description": "0612345678"}
        with patch.object(ws.requests, "post", return_value=mock_r), \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "save_all_appointments"), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True):
            h_ann.do_POST()
        self.assertEqual(codes_ann[0], 200)
        self.assertEqual(json.loads(h_ann.wfile.getvalue().decode("utf-8"))["status"], "success")

        h_cr, codes_cr = self._make_post_handler("/api/creneaux_disponibles", {
            "secteur": "Urrugne", "nom_animal": "Rex", "espece": "Chien", "race": "Caniche", "telephone": ""
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "charger_overrides_categories", return_value={}):
            h_cr.do_POST()
        self.assertEqual(codes_cr[0], 200)
        res_cr = json.loads(h_cr.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res_cr["status"], "success")
        self.assertTrue(len(res_cr["jours"]) > 0)

    def test_logs_pin_protection(self):
        h_no, codes_no = self._make_get_handler("/logs")
        h_no.do_GET()
        self.assertEqual(codes_no[0], 401)

        h_hdr, codes_hdr = self._make_get_handler("/logs", pin=ws.PRO_PIN)
        h_hdr.do_GET()
        self.assertEqual(codes_hdr[0], 200)

        h_qs, codes_qs = self._make_get_handler(f"/logs?pin={ws.PRO_PIN}")
        h_qs.do_GET()
        self.assertEqual(codes_qs[0], 200)

    def test_apps_script_502_html_error_handled_cleanly(self):
        mock_html_502 = MagicMock(status_code=502, text="<html><body>Bad Gateway</body></html>")
        mock_html_502.json.side_effect = ValueError("No JSON")

        h_save, codes_save = self._make_post_handler("/api/pro/client/save", {
            "id": "CANIN-999", "nom_animal": "TestDog", "nom_maitre": "TestOwner", "cat": "B"
        }, pin=ws.PRO_PIN)
        with patch.object(ws.requests, "post", return_value=mock_html_502):
            h_save.do_POST()
        self.assertEqual(codes_save[0], 502)
        self.assertEqual(json.loads(h_save.wfile.getvalue().decode("utf-8"))["status"], "error")

        h_mv, codes_mv = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev1", "new_date": "2026-12-08", "new_heure": "10:00"
        }, pin=ws.PRO_PIN)
        with patch.object(ws.requests, "post", return_value=mock_html_502):
            h_mv.do_POST()
        self.assertEqual(codes_mv[0], 502)
        self.assertEqual(json.loads(h_mv.wfile.getvalue().decode("utf-8"))["status"], "error")

    def test_api_reserver_business_validation(self):
        # 1. Mauvais format de date -> 400
        h_fmt, codes_fmt = self._make_post_handler("/api/reserver", {
            "nom_animal": "Rex", "nom_maitre": "Dupont", "telephone": "0612345678",
            "secteur": "Urrugne", "date_choisie": "08/12/2026", "heure_choisie": "10:00"
        })
        with patch.object(ws, "charger_overrides_categories", return_value={}):
            h_fmt.do_POST()
        self.assertEqual(codes_fmt[0], 400)

        # 2. Mauvais secteur (2026-12-03 est un jeudi -> Saint-Pée, pas Urrugne)
        h_sec, codes_sec = self._make_post_handler("/api/reserver", {
            "nom_animal": "Rex", "nom_maitre": "Dupont", "telephone": "0612345678",
            "secteur": "Urrugne", "date_choisie": "2026-12-03", "heure_choisie": "10:00"
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "charger_overrides_categories", return_value={}):
            h_sec.do_POST()
        self.assertEqual(codes_sec[0], 200)
        self.assertEqual(json.loads(h_sec.wfile.getvalue().decode("utf-8"))["status"], "error")

        # 3. Hors horaires (2026-12-01 est un mardi -> Urrugne, mais 13:15 est hors horaires)
        h_hr, codes_hr = self._make_post_handler("/api/reserver", {
            "nom_animal": "Rex", "nom_maitre": "Dupont", "telephone": "0612345678",
            "secteur": "Urrugne", "date_choisie": "2026-12-01", "heure_choisie": "13:15"
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "charger_overrides_categories", return_value={}):
            h_hr.do_POST()
        self.assertEqual(codes_hr[0], 200)
        self.assertEqual(json.loads(h_hr.wfile.getvalue().decode("utf-8"))["status"], "error")

    def test_pro_agenda_multiday_and_allday_and_malformed_time(self):
        tz = timezone(timedelta(hours=1))
        yesterday = (datetime.now(tz) - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow = (datetime.now(tz) + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        fake_live = [{
            "id": "ev_multi",
            "start": yesterday.isoformat(),
            "end": tomorrow.isoformat(),
            "allDay": True,
            "title": "Congés Maroc",
            "description": "",
            "calendarName": "Sandrine Perso",
        }]
        h, codes = self._make_get_handler("/api/pro/agenda", pin=ws.PRO_PIN)
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live):
            h.do_GET()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(len(res["events"]), 1)
        self.assertTrue(res["events"][0]["allDay"])

        # Malformed time in _expand_live_events_to_appts / obtenir_tous_les_creneaux_disponibles
        self.assertEqual(ws._parse_hour_safe("invalid"), 9)
        self.assertEqual(ws._parse_hour_safe(""), 9)
        self.assertEqual(ws._parse_hour_safe("14:30:00"), 14)

    def test_api_reserver_replace_overlapping_own_slot_succeeds(self):
        # 2026-12-01 est un mardi (Urrugne) ; un RDV 09:00-09:30 ouvre les :30 du matin,
        # et on déplace ev_self de 10:00-11:00 vers 10:30-11:30
        fake_live = [
            {
                "id": "ev_cat_a",
                "start": "2026-12-01T09:00:00+01:00",
                "end": "2026-12-01T09:30:00+01:00",
                "title": "09h00 à 09h30\nMimi",
                "description": "",
            },
            {
                "id": "ev_self",
                "start": "2026-12-01T10:00:00+01:00",
                "end": "2026-12-01T11:00:00+01:00",
                "title": "10h00 à 11h00\nRex (Dupont)",
                "description": "Tél : 0612345678",
            },
        ]
        h, codes = self._make_post_handler("/api/reserver", {
            "nom_animal": "Rex",
            "nom_maitre": "Dupont",
            "telephone": "0612345678",
            "secteur": "Urrugne",
            "espece": "Chien",
            "race": "Caniche",
            "date_choisie": "2026-12-01",
            "heure_choisie": "10:30",
            "doublon_decision": "replace",
            "existing_event_id": "ev_self",
            "existing_date": "2026-12-01",
        })
        mock_mv = MagicMock(status_code=200)
        mock_mv.json.return_value = {"status": "success", "eventId": "ev_self"}
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live), \
             patch.object(ws, "charger_overrides_categories", return_value={}), \
             patch.object(ws.requests, "post", return_value=mock_mv) as mock_post, \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True):
            h.do_POST()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["status"], "success")
        self.assertEqual(mock_post.call_args.kwargs["json"]["action"], "move")
        self.assertEqual(mock_post.call_args.kwargs["json"]["eventId"], "ev_self")

    def test_pro_rdv_deplacer_duration_update_and_validation(self):
        # 1. Modification de durée à 30 min -> new_end == new_start + 30 min
        h_30, codes_30 = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev_dur",
            "old_date": "2026-12-01",
            "new_date": "2026-12-01",
            "new_heure": "10:00",
            "duree_minutes": 30,
        }, pin=ws.PRO_PIN)
        mock_r = MagicMock(status_code=200)
        mock_r.json.return_value = {"status": "success", "message": "Déplacé"}
        with patch.object(ws.requests, "post", return_value=mock_r) as mock_post:
            h_30.do_POST()
        self.assertEqual(codes_30[0], 200)
        sent = mock_post.call_args.kwargs["json"]
        dt_s = datetime.fromisoformat(sent["new_start"])
        dt_e = datetime.fromisoformat(sent["new_end"])
        self.assertEqual(int((dt_e - dt_s).total_seconds() // 60), 30)

        # 2. Durée 0 -> HTTP 400
        h_zero, codes_zero = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev_dur",
            "new_date": "2026-12-01",
            "new_heure": "10:00",
            "duree_minutes": 0,
        }, pin=ws.PRO_PIN)
        h_zero.do_POST()
        self.assertEqual(codes_zero[0], 400)

        # 3. Durée "abc" -> HTTP 400
        h_abc, codes_abc = self._make_post_handler("/api/pro/rdv/deplacer", {
            "eventId": "ev_dur",
            "new_date": "2026-12-01",
            "new_heure": "10:00",
            "duree_minutes": "abc",
        }, pin=ws.PRO_PIN)
        h_abc.do_POST()
        self.assertEqual(codes_abc[0], 400)

    def test_pro_agenda_90_days_and_views_in_pro_html(self):
        import os
        tz = timezone(timedelta(hours=1))
        in_60d = (datetime.now(tz) + timedelta(days=60)).replace(hour=14, minute=0, second=0, microsecond=0)
        fake_live = [{
            "id": "ev_60d",
            "start": in_60d.isoformat(),
            "end": (in_60d + timedelta(hours=1)).isoformat(),
            "title": "14h00 à 15h00\nLuna (Caniche)",
            "description": "Tél : 0611223344",
            "calendarName": "CANINS MOBILE",
        }]
        h, codes = self._make_get_handler("/api/pro/agenda", pin=ws.PRO_PIN)
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live):
            h.do_GET()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(len(res["events"]), 1)
        self.assertEqual(res["events"][0]["id"], "ev_60d")

        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "pro.html"), "r", encoding="utf-8") as f:
            pro_html = f.read()
        self.assertIn("setAgendaView('day')", pro_html)
        self.assertIn("setAgendaView('week')", pro_html)
        self.assertIn("setAgendaView('month')", pro_html)
        self.assertIn("month-grid", pro_html)
        self.assertIn("renderAgendaCard", pro_html)
        self.assertNotIn("toISOString().slice(0, 10)", pro_html)
        self.assertNotRegex(pro_html, r"\bconfirm\(")
        self.assertNotRegex(pro_html, r"onclick='[^']*JSON")

    def test_pro_agenda_365_days_and_year_view(self):
        import os
        tz = timezone(timedelta(hours=1))
        in_300d = (datetime.now(tz) + timedelta(days=300)).replace(hour=10, minute=0, second=0, microsecond=0)
        in_380d = (datetime.now(tz) + timedelta(days=380)).replace(hour=10, minute=0, second=0, microsecond=0)
        fake_live = [
            {
                "id": "ev_300d",
                "start": in_300d.isoformat(),
                "end": (in_300d + timedelta(hours=1)).isoformat(),
                "title": "10h00 à 11h00\nMilo (Caniche)",
                "description": "Tél : 0611223344",
                "calendarName": "CANINS MOBILE",
            },
            {
                "id": "ev_380d",
                "start": in_380d.isoformat(),
                "end": (in_380d + timedelta(hours=1)).isoformat(),
                "title": "10h00 à 11h00\nTropLoin",
                "description": "",
                "calendarName": "CANINS MOBILE",
            },
        ]
        h, codes = self._make_get_handler("/api/pro/agenda", pin=ws.PRO_PIN)
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live) as mock_fetch:
            h.do_GET()
        mock_fetch.assert_called_once_with(jours=366)
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        ids = [e["id"] for e in res["events"]]
        self.assertIn("ev_300d", ids)
        self.assertNotIn("ev_380d", ids)

        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "pro.html"), "r", encoding="utf-8") as f:
            pro_html = f.read()
        self.assertIn("Agenda en direct (1 an)", pro_html)
        self.assertIn("view-btn-year", pro_html)
        self.assertIn("setAgendaView('year')", pro_html)
        self.assertIn("year-grid", pro_html)
        self.assertIn("openMonthFromYear", pro_html)
        self.assertIn("openDayFromYear", pro_html)
        self.assertNotIn("90 jours", pro_html)

    def test_pro_historique_requires_pin_and_returns_data(self):
        h_no, codes_no = self._make_get_handler("/api/pro/historique")
        h_no.do_GET()
        self.assertEqual(codes_no[0], 401)

        mock_r = MagicMock(status_code=200)
        mock_r.json.return_value = {
            "status": "success",
            "historique": [{"type_action": "create", "source": "web", "animal": "Rex", "date_rdv": "2026-12-08"}]
        }
        h_ok, codes_ok = self._make_get_handler("/api/pro/historique", pin=ws.PRO_PIN)
        with patch.object(ws.requests, "get", return_value=mock_r):
            h_ok.do_GET()
        self.assertEqual(codes_ok[0], 200)
        res = json.loads(h_ok.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["historique"][0]["source"], "web")

    def test_api_reserver_and_annuler_pass_source_web(self):
        # 1. Création via /api/reserver -> source="web"
        h_cre, codes_cre = self._make_post_handler("/api/reserver", {
            "nom_animal": "Pixel",
            "nom_maitre": "Martin",
            "telephone": "0611223344",
            "secteur": "Urrugne",
            "espece": "Chien",
            "race": "Caniche",
            "date_choisie": "2026-12-08",
            "heure_choisie": "10:00",
        })
        mock_post_ok = MagicMock(status_code=200)
        mock_post_ok.json.return_value = {"status": "success", "eventId": "ev_new_web"}
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "charger_overrides_categories", return_value={}), \
             patch.object(ws.requests, "post", return_value=mock_post_ok) as mock_post, \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True):
            h_cre.do_POST()
        self.assertEqual(codes_cre[0], 200)
        self.assertEqual(mock_post.call_args.kwargs["json"]["source"], "web")

        # 2. Déplacement via /api/reserver (doublon_decision="replace") -> source="web"
        fake_live = [{
            "id": "ev_self",
            "start": "2026-12-08T10:00:00+01:00",
            "end": "2026-12-08T11:00:00+01:00",
            "title": "10h00 à 11h00\nPixel (Martin)",
            "description": "0611223344",
        }]
        h_rep, codes_rep = self._make_post_handler("/api/reserver", {
            "nom_animal": "Pixel",
            "nom_maitre": "Martin",
            "telephone": "0611223344",
            "secteur": "Urrugne",
            "espece": "Chien",
            "race": "Caniche",
            "date_choisie": "2026-12-08",
            "heure_choisie": "11:00",
            "doublon_decision": "replace",
            "existing_event_id": "ev_self",
            "existing_date": "2026-12-08",
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live), \
             patch.object(ws, "charger_overrides_categories", return_value={}), \
             patch.object(ws.requests, "post", return_value=mock_post_ok) as mock_post2, \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True):
            h_rep.do_POST()
        self.assertEqual(codes_rep[0], 200)
        self.assertEqual(mock_post2.call_args.kwargs["json"]["source"], "web")

        # 3. Annulation via /api/annuler -> source="web"
        h_ann, codes_ann = self._make_post_handler("/api/annuler", {
            "telephone": "0611223344",
            "nom_animal": "Pixel",
        })
        mock_del_ok = MagicMock(status_code=200)
        mock_del_ok.json.return_value = {"status": "success", "title": "Pixel", "start": "2026-12-08T10:30:00+01:00", "description": "0611223344"}
        with patch.object(ws.requests, "post", return_value=mock_del_ok) as mock_post3, \
             patch.object(ws, "send_telegram_message"), \
             patch.object(ws, "save_all_appointments"), \
             patch.object(ws, "envoyer_sms_macrodroid", return_value=True):
            h_ann.do_POST()
        self.assertEqual(codes_ann[0], 200)
        self.assertEqual(mock_post3.call_args.kwargs["json"]["source"], "web")

    def test_static_historique_and_agenda_search_in_pro_and_gas(self):
        import os
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "pro.html"), "r", encoding="utf-8") as f:
            pro_html = f.read()
        with open(os.path.join(base, "Code_GoogleAppsScript_Complet.js"), "r", encoding="utf-8") as f:
            gas_js = f.read()

        self.assertIn('id="agenda-search"', pro_html)
        self.assertIn('id="tab-historique"', pro_html)
        self.assertIn("chargerHistorique", pro_html)
        self.assertRegex(pro_html, r"nav\.bottom-nav\s*\{[^}]*grid-template-columns:\s*repeat\(4,\s*1fr\)")
        self.assertIn("Historique_Reservations", gas_js)
        self.assertIn("get_historique_rdv", gas_js)
        self.assertIn("delete_client", gas_js)
        self.assertIn("function deleteCustomClient", gas_js)
        self.assertIn("function syncClientToGoogleContacts", gas_js)
        self.assertIn("People.People.createContact", gas_js)
        self.assertNotIn("notifierSandrineEmail(delMeta)", gas_js)
        self.assertNotIn("notifierSandrineEmail(moveMeta)", gas_js)
        self.assertNotIn("notifierSandrineEmail(createMeta)", gas_js)
        self.assertIn('id="btn-delete-client"', pro_html)
        self.assertIn('id="rdv-heure-select"', pro_html)
        self.assertIn('id="mm-heure-select"', pro_html)
        self.assertIn("remplirSelectCreneaux", pro_html)
        self.assertIn("CRENEAUX_SLOTS", pro_html)
        self.assertIn("Autre horaire (saisie libre)", pro_html)

    def test_pro_client_delete_and_sorondo_dedup(self):
        import os
        # 1. Vérifier la déduplication Sorondo / Indy dans clients_db.json
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clients_db.json")
        with open(db_path, "r", encoding="utf-8") as f:
            raw_db = json.load(f)
        sorondo_entries = [c for c in raw_db if "sorondo" in (c.get("nom_maitre") or "").lower()]
        self.assertEqual(len(sorondo_entries), 1)
        self.assertEqual(sorondo_entries[0]["id"], "CANIN-0204")
        self.assertEqual(sorondo_entries[0]["nom_maitre"], "Sorondo")

        # 2. PIN requis sur /api/pro/client/delete
        h_no, codes_no = self._make_post_handler("/api/pro/client/delete", {"id": "CANIN-FAKE"})
        h_no.do_POST()
        self.assertEqual(codes_no[0], 401)

        # 3. Suppression en mémoire (copie temporaire) + appel Apps Script delete_client
        fake_entry = {"id": "CANIN-TEST-DEL", "nom_animal": "TestDel", "nom_maitre": "OwnerDel"}
        orig_db = list(ws.CLIENTS_DB)
        ws.CLIENTS_DB.append(fake_entry)
        try:
            mock_r = MagicMock(status_code=200)
            mock_r.json.return_value = {"status": "success", "deleted": True}
            h_ok, codes_ok = self._make_post_handler("/api/pro/client/delete", {
                "id": "CANIN-TEST-DEL",
                "nom_animal": "TestDel",
                "nom_maitre": "OwnerDel",
            }, pin=ws.PRO_PIN)
            with patch.object(ws, "_atomic_write_json") as mock_write, \
                 patch.object(ws.requests, "post", return_value=mock_r) as mock_post:
                h_ok.do_POST()
            self.assertEqual(codes_ok[0], 200)
            res = json.loads(h_ok.wfile.getvalue().decode("utf-8"))
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["deleted_local"], 1)
            self.assertFalse(any(c.get("id") == "CANIN-TEST-DEL" for c in ws.CLIENTS_DB))
            mock_write.assert_called_once()
            self.assertEqual(mock_post.call_args.kwargs["json"]["action"], "delete_client")
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_pro_client_delete_by_id_never_deletes_homonym(self):
        orig_db = list(ws.CLIENTS_DB)
        c1 = {"id": "CANIN-HOM-1", "nom_animal": "Bella", "nom_maitre": "Dupont", "tel": "0600000001"}
        c2 = {"id": "CANIN-HOM-2", "nom_animal": "Bella", "nom_maitre": "Dupont", "tel": "0600000002"}
        ws.CLIENTS_DB.extend([c1, c2])
        try:
            mock_r = MagicMock(status_code=200)
            mock_r.json.return_value = {"status": "success", "deleted": True}
            h, codes = self._make_post_handler("/api/pro/client/delete", {
                "id": "CANIN-HOM-1",
                "nom_animal": "Bella",
                "nom_maitre": "Dupont",
            }, pin=ws.PRO_PIN)
            with patch.object(ws, "_atomic_write_json"), \
                 patch.object(ws.requests, "post", return_value=mock_r):
                h.do_POST()
            self.assertEqual(codes[0], 200)
            self.assertFalse(any(c.get("id") == "CANIN-HOM-1" for c in ws.CLIENTS_DB))
            self.assertTrue(any(c.get("id") == "CANIN-HOM-2" for c in ws.CLIENTS_DB))
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_clients_db_cats_cat_a_and_auger_regis(self):
        import os
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clients_db.json")
        with open(db_path, "r", encoding="utf-8") as f:
            raw_txt = f.read()
        raw_db = json.loads(raw_txt)

        non_a_cats = [c["id"] for c in raw_db if c.get("espece") == "Chat" and (c.get("cat") != "A" or c.get("duree") != "0h30")]
        self.assertEqual(non_a_cats, [])

        auger = [c for c in raw_db if c.get("id") == "CANIN-0556"]
        self.assertEqual(len(auger), 1)
        self.assertEqual(auger[0]["nom_maitre"], "Jean-Christophe Auger")
        self.assertEqual(auger[0]["nom_animal"], "Régis")
        self.assertEqual(auger[0]["cat"], "A")
        self.assertEqual(auger[0]["duree"], "0h30")
        self.assertEqual(auger[0]["tel"], "06 30 93 32 04")
        self.assertEqual(auger[0]["tels_clean"], ["0630933204"])

        cooper = [c for c in raw_db if c.get("id") == "CANIN-0094"]
        self.assertEqual(len(cooper), 1)
        self.assertEqual(cooper[0]["nom_maitre"], "Christophe")
        self.assertEqual(cooper[0]["nom_animal"], "Cooper")
        self.assertEqual(cooper[0]["tel"], "06 74 57 58 00")
        self.assertEqual(cooper[0]["tels_clean"], ["0674575800"])

        self.assertFalse(any(c.get("id") == "CANIN-0557" for c in raw_db))
        self.assertNotIn("0669740093", raw_txt.replace(" ", ""))

    def test_pro_clients_phone_search_no_cross_number_false_positive(self):
        orig_db = list(ws.CLIENTS_DB)
        ws.CLIENTS_DB[:] = [{
            "id": "CANIN-TEL-1",
            "nom_animal": "TestTel",
            "nom_maitre": "OwnerTel",
            "race": "Caniche",
            "secteur": "Urrugne",
            "tel": "06 11 22 33 44",
            "tels_clean": ["0611223344", "0755667788"],
        }]
        try:
            # "440755" est à cheval entre 0611223344 et 0755667788 -> ne doit PAS matcher
            h_bad, codes_bad = self._make_get_handler("/api/pro/clients?q=440755", pin=ws.PRO_PIN)
            h_bad.do_GET()
            self.assertEqual(codes_bad[0], 200)
            self.assertEqual(json.loads(h_bad.wfile.getvalue().decode("utf-8"))["count"], 0)

            # "07 55" (chiffres seuls >= 2) -> doit matcher
            h_ok, codes_ok = self._make_get_handler("/api/pro/clients?q=07%2055", pin=ws.PRO_PIN)
            h_ok.do_GET()
            self.assertEqual(codes_ok[0], 200)
            self.assertEqual(json.loads(h_ok.wfile.getvalue().decode("utf-8"))["count"], 1)
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_pro_client_save_contacts_sync_created(self):
        orig_db = list(ws.CLIENTS_DB)
        try:
            mock_r = MagicMock(status_code=200)
            mock_r.json.return_value = {
                "status": "success",
                "message": "Fiche enregistrée",
                "contacts_sync": {"ok": True, "action": "created"},
                "client": {"id": "CANIN-NEW-GC", "nom_animal": "Nougat", "nom_maitre": "Claire"},
            }
            h, codes = self._make_post_handler("/api/pro/client/save", {
                "nom_animal": "Nougat",
                "nom_maitre": "Claire",
                "telephone": "0612345678",
                "cat": "B",
            }, pin=ws.PRO_PIN)
            with patch.object(ws.requests, "post", return_value=mock_r):
                h.do_POST()
            self.assertEqual(codes[0], 200)
            res = json.loads(h.wfile.getvalue().decode("utf-8"))
            self.assertEqual(res["contacts_sync"]["action"], "created")
            self.assertEqual(res["message"], "Fiche enregistrée + ajoutée à Google Contacts !")
        finally:
            ws.CLIENTS_DB[:] = orig_db

    def test_full_hours_only_when_half_day_empty(self):
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]):
            jours = ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B", max_jours=2)
        self.assertTrue(len(jours) >= 1)
        # Prendre un jour complet futur (le 2e jour pour éviter le filtre heure courante du jour même)
        j = jours[-1]
        heures = [c["heure"] for c in j["creneaux"]]
        self.assertEqual(heures, ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"])
        self.assertNotIn("09:30", heures)
        self.assertNotIn("14:30", heures)

    def test_half_hours_open_only_on_half_day_with_30min_rdv(self):
        tz = timezone(timedelta(hours=1))
        now_p = datetime.now(tz)
        # Trouver le prochain mardi (weekday == 1 -> Urrugne) dans le futur
        d = (now_p + timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)
        while d.weekday() != 1:
            d += timedelta(days=1)
        target_date = d.strftime("%Y-%m-%d")
        fake_live = [{
            "id": "ev_cat_c",
            "start": d.isoformat(),
            "end": (d + timedelta(minutes=90)).isoformat(),
            "title": "09h00 à 10h30\nGrosChien",
            "description": "Catégorie C (90 min)",
        }]
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=fake_live):
            jours = ws.obtenir_tous_les_creneaux_disponibles("Urrugne", 60, "B", max_jours=10)
        jour_cible = next((x for x in jours if x["date"] == target_date), None)
        self.assertIsNotNone(jour_cible)
        heures = [c["heure"] for c in jour_cible["creneaux"]]
        # Matin ouvert en :30 (10:30, 11:30), après-midi encore vide en heures pleines uniquement
        self.assertIn("10:30", heures)
        self.assertIn("11:30", heures)
        aprem_heures = [h for h in heures if h >= "14:00"]
        self.assertEqual(aprem_heures, ["14:00", "15:00", "16:00", "17:00"])

    def test_api_reserver_refuses_half_hour_on_empty_morning(self):
        h, codes = self._make_post_handler("/api/reserver", {
            "nom_animal": "Rex",
            "nom_maitre": "Dupont",
            "telephone": "0612345678",
            "secteur": "Urrugne",
            "espece": "Chien",
            "race": "Caniche",
            "date_choisie": "2026-12-08",
            "heure_choisie": "09:30",
        })
        with patch.object(ws, "obtenir_evenements_google_calendar_direct", return_value=[]), \
             patch.object(ws, "charger_overrides_categories", return_value={}):
            h.do_POST()
        self.assertEqual(codes[0], 200)
        res = json.loads(h.wfile.getvalue().decode("utf-8"))
        self.assertEqual(res["status"], "error")
        self.assertIn("demi-heure", res["message"].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
