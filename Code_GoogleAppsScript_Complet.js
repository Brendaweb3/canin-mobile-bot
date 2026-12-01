// =========================================================================
// GOOGLE APPS SCRIPT POUR LA CANIN MOBILE (SANDRINE HIRIART)
// Agenda ID : 7617be8edad0ef0e86a8b6c2f0b50ab7cc9d0c60e3cf40a512f40542ed3d849c@group.calendar.google.com
// Version 13 : Multi-agendas temps réel + Sheets storage + LockService + Europe/Paris
// =========================================================================

var CALENDAR_ID = "7617be8edad0ef0e86a8b6c2f0b50ab7cc9d0c60e3cf40a512f40542ed3d849c@group.calendar.google.com";
var SHEET_NAME = "CaninMobile_Categories_Animaux";

function normalizeText(txt) {
  if (!txt) return "";
  return txt.toString().toLowerCase()
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .trim();
}

function getOrCreateOverridesSheet() {
  var props = PropertiesService.getScriptProperties();
  var sheetId = props.getProperty("OVERRIDES_SHEET_ID");
  var ss = null;
  if (sheetId) {
    try { ss = SpreadsheetApp.openById(sheetId); } catch (e) { ss = null; }
  }
  if (!ss) {
    ss = SpreadsheetApp.create(SHEET_NAME);
    var sh = ss.getActiveSheet();
    sh.setName("Corrections_Categories");
    sh.appendRow(["Animal", "Categorie", "Race", "Maitre", "Date_MAJ"]);
    props.setProperty("OVERRIDES_SHEET_ID", ss.getId());
  }
  return ss;
}

function getOrCreateClientsSheet(ss) {
  var sh = ss.getSheetByName("Clients_Ajoutes");
  if (!sh) {
    sh = ss.insertSheet("Clients_Ajoutes");
    sh.appendRow(["ID", "Maitre", "Animal", "Espece", "Race", "Categorie", "Duree", "Secteur", "Telephone", "Date_Ajout"]);
  }
  return sh;
}

function loadCategoryOverrides() {
  var overrides = {};
  var props = PropertiesService.getScriptProperties();
  var raw = props.getProperty("CATEGORY_OVERRIDES");
  if (raw) {
    try {
      var legacy = JSON.parse(raw);
      if (legacy && typeof legacy === "object") {
        for (var k in legacy) {
          if (Object.prototype.hasOwnProperty.call(legacy, k)) {
            overrides[k] = legacy[k];
          }
        }
      }
    } catch (e) {}
  }
  try {
    var ss = getOrCreateOverridesSheet();
    var sh = ss.getSheetByName("Corrections_Categories") || ss.getSheets()[0];
    if (sh) {
      var rows = sh.getDataRange().getValues();
      for (var i = 1; i < rows.length; i++) {
        var nomA = (rows[i][0] || "").toString().trim();
        var key = normalizeText(nomA);
        if (!key) continue;
        overrides[key] = {
          nom_animal: nomA,
          cat: ((rows[i][1] || "B").toString().trim() || "B").toUpperCase(),
          race: (rows[i][2] || "").toString().trim(),
          nom_maitre: (rows[i][3] || "").toString().trim(),
          updated: (rows[i][4] || "").toString()
        };
      }
    }
  } catch (eSh) {}
  return overrides;
}

function loadCustomClients() {
  var list = [];
  var byKey = {};
  var props = PropertiesService.getScriptProperties();
  var raw = props.getProperty("CUSTOM_CLIENTS");
  if (raw) {
    try {
      var legacy = JSON.parse(raw);
      if (Array.isArray(legacy)) {
        for (var j = 0; j < legacy.length; j++) {
          var lc = legacy[j];
          if (!lc || !lc.nom_animal) continue;
          var lk = lc.id ? ("id:" + lc.id) : (normalizeText(lc.nom_animal) + "|" + normalizeText(lc.nom_maitre));
          byKey[lk] = list.length;
          list.push(lc);
        }
      }
    } catch (e) {}
  }
  try {
    var ss = getOrCreateOverridesSheet();
    var sh = getOrCreateClientsSheet(ss);
    var rows = sh.getDataRange().getValues();
    for (var i = 1; i < rows.length; i++) {
      var r = rows[i];
      var cid = (r[0] || "").toString().trim();
      var nomM = (r[1] || "").toString().trim();
      var nomA = (r[2] || "").toString().trim();
      if (!nomA) continue;
      var tel = (r[8] || "").toString().trim();
      var telClean = tel.replace(/\D/g, "");
      var fiche = {
        id: cid || ("CANIN-TG-" + i),
        nom_maitre: nomM || "Non précisé",
        nom_animal: nomA,
        espece: (r[3] || "Chien").toString().trim(),
        race: (r[4] || "Non précisée").toString().trim(),
        cat: ((r[5] || "B").toString().trim() || "B").toUpperCase(),
        duree: (r[6] || "1h00").toString().trim(),
        secteur: (r[7] || "Urrugne").toString().trim(),
        tel: tel,
        tels_clean: telClean ? [telClean] : [],
        updated: (r[9] || "").toString()
      };
      var kId = cid ? ("id:" + cid) : "";
      var kName = normalizeText(nomA) + "|" + normalizeText(nomM);
      if (kId && Object.prototype.hasOwnProperty.call(byKey, kId)) {
        list[byKey[kId]] = fiche;
      } else if (Object.prototype.hasOwnProperty.call(byKey, kName)) {
        list[byKey[kName]] = fiche;
      } else {
        if (kId) byKey[kId] = list.length;
        byKey[kName] = list.length;
        list.push(fiche);
      }
    }
  } catch (eSh) {}
  return list;
}

function saveCustomClient(c) {
  var nomM = (c.nom_maitre || "").trim();
  var nomA = (c.nom_animal || "").trim();
  if (!nomA) return { status: "error", message: "Nom d'animal manquant" };

  var reqId = (c.id || "").toString().trim();
  var cat = (c.cat || c.categorie || "B").toUpperCase();
  var dur = cat === "A" ? "0h30" : (cat === "C" ? "1h30" : (cat === "D" ? "2h00" : "1h00"));
  var tel = (c.tel || c.telephone || "").trim();
  var race = (c.race || "Non précisée").trim();
  var espece = (c.espece || "Chien").trim();
  var secteur = (c.secteur || "Urrugne").trim();
  var nowStr = Utilities.formatDate(new Date(), "Europe/Paris", "dd/MM/yyyy HH:mm");

  var fiche = {
    id: reqId,
    nom_maitre: nomM || "Non précisé",
    nom_animal: nomA,
    espece: espece,
    race: race,
    cat: cat,
    duree: dur,
    secteur: secteur,
    tel: tel,
    tels_clean: tel ? [tel.replace(/\D/g, "")] : [],
    updated: nowStr
  };

  var sheetUrl = "";
  try {
    var ss = getOrCreateOverridesSheet();
    sheetUrl = ss.getUrl();
    var sh = getOrCreateClientsSheet(ss);
    var rows = sh.getDataRange().getValues();
    var foundRow = -1;
    for (var i = 1; i < rows.length; i++) {
      var rowId = (rows[i][0] || "").toString().trim();
      var rowMaitre = normalizeText(rows[i][1]);
      var rowAnimal = normalizeText(rows[i][2]);
      if ((reqId && rowId === reqId) ||
          (rowAnimal === normalizeText(nomA) && rowMaitre === normalizeText(nomM))) {
        foundRow = i + 1;
        if (!fiche.id) fiche.id = rowId;
        break;
      }
    }
    if (!fiche.id) {
      fiche.id = "CANIN-TG-" + rows.length;
    }
    var rowValues = [[fiche.id, fiche.nom_maitre, fiche.nom_animal, fiche.espece, fiche.race, fiche.cat, fiche.duree, fiche.secteur, fiche.tel, nowStr]];
    if (foundRow > 0) {
      sh.getRange(foundRow, 1, 1, 10).setValues(rowValues);
    } else {
      sh.appendRow(rowValues[0]);
    }
  } catch (eSh) {
    if (!fiche.id) fiche.id = "CANIN-TG-" + Date.now();
  }

  return { status: "success", message: "Fiche enregistrée : " + fiche.nom_animal + " (" + fiche.nom_maitre + " - " + fiche.race + ", Cat. " + fiche.cat + ")", client: fiche, sheet_url: sheetUrl };
}

function saveCategoryOverride(nomAnimal, categorie, race, maitre) {
  var key = normalizeText(nomAnimal);
  if (!key) return { status: "error", message: "Nom d'animal manquant" };

  var nowStr = Utilities.formatDate(new Date(), "Europe/Paris", "dd/MM/yyyy HH:mm");
  var catUp = (categorie || "B").toUpperCase();
  var overrideObj = {
    nom_animal: nomAnimal,
    cat: catUp,
    race: race || "",
    nom_maitre: maitre || "",
    updated: nowStr
  };

  // Stockage principal dans Google Sheets (évite la limite de 9 Ko de PropertiesService)
  var sheetUrl = "";
  try {
    var ss = getOrCreateOverridesSheet();
    sheetUrl = ss.getUrl();
    var sh = ss.getSheetByName("Corrections_Categories") || ss.getSheets()[0];
    var rows = sh.getDataRange().getValues();
    var updatedRow = false;
    for (var i = 1; i < rows.length; i++) {
      if (normalizeText(rows[i][0]) === key) {
        sh.getRange(i + 1, 1, 1, 5).setValues([[nomAnimal, catUp, race || rows[i][2], maitre || rows[i][3], nowStr]]);
        updatedRow = true;
        break;
      }
    }
    if (!updatedRow) {
      sh.appendRow([nomAnimal, catUp, race || "", maitre || "", nowStr]);
    }
  } catch (eSheet) {}

  return {
    status: "success",
    message: "Catégorie mise à jour : " + nomAnimal + " -> Cat. " + catUp,
    sheet_url: sheetUrl,
    override: overrideObj
  };
}

function escapeRegexStr(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function findMatchingEvent(cal, targetDate, targetNom, targetTel, eventId, targetMaitre) {
  if (eventId) {
    try {
      var byId = cal.getEventById(eventId);
      if (byId) return byId;
    } catch (e) {}
  }

  var searchStart = targetDate
    ? Utilities.parseDate(targetDate + " 00:00:00", "Europe/Paris", "yyyy-MM-dd HH:mm:ss")
    : new Date(Date.now() - 86400000);
  var searchEnd = targetDate
    ? Utilities.parseDate(targetDate + " 23:59:59", "Europe/Paris", "yyyy-MM-dd HH:mm:ss")
    : new Date(Date.now() + 120 * 86400000);
  var events = cal.getEvents(searchStart, searchEnd);
  var normNom = normalizeText(targetNom);
  var cleanTel = (targetTel || "").replace(/\D/g, "").trim();
  var nomRegex = (normNom && normNom.length >= 2)
    ? new RegExp("(^|[^a-z0-9])" + escapeRegexStr(normNom) + "($|[^a-z0-9])")
    : null;

  var animalCandidate = null;

  for (var i = 0; i < events.length; i++) {
    var ev = events[i];
    var evTitle = normalizeText(ev.getTitle());
    var evDescRaw = normalizeText(ev.getDescription());
    var evCombinedDigits = (evTitle + " " + evDescRaw).replace(/\D/g, "");
    var evPhones = (ev.getTitle() + " " + ev.getDescription()).replace(/[\s.-]/g, "").match(/0[1-9]\d{8}/g) || [];

    var matchTel = cleanTel.length >= 8 && evCombinedDigits.indexOf(cleanTel) !== -1;
    if (matchTel) {
      return ev;
    }

    var telContradicts = false;
    if (cleanTel.length >= 8 && evPhones.length > 0) {
      var targetLast8 = cleanTel.slice(-8);
      var anySame = false;
      for (var p = 0; p < evPhones.length; p++) {
        if (evPhones[p].slice(-8) === targetLast8) {
          anySame = true;
          break;
        }
      }
      if (!anySame) telContradicts = true;
    }

    if (!telContradicts && !animalCandidate && nomRegex && (nomRegex.test(evTitle) || nomRegex.test(evDescRaw))) {
      animalCandidate = ev;
    }
  }
  return animalCandidate;
}

function getActiveWorkCalendars() {
  var result = [];
  var seen = {};
  var mainCal = CalendarApp.getCalendarById(CALENDAR_ID);
  if (mainCal) {
    result.push({ cal: mainCal, name: mainCal.getName() || "CANINS MOBILE", mode: "full" });
    seen[mainCal.getId()] = true;
  }
  try {
    var allCals = CalendarApp.getAllCalendars();
    for (var i = 0; i < allCals.length; i++) {
      var c = allCals[i];
      var cid = c.getId();
      if (seen[cid]) continue;
      var n = normalizeText(c.getName());
      if (!n) continue;
      if (n.indexOf("anniversaire") !== -1 || n.indexOf("birthday") !== -1 || n.indexOf("ferie") !== -1 || n.indexOf("holiday") !== -1 || n.indexOf("task") !== -1) {
        continue;
      }
      if (n.indexOf("canins") !== -1 || n.indexOf("canin") !== -1) {
        result.push({ cal: c, name: c.getName(), mode: "full" });
        seen[cid] = true;
      } else if (n.indexOf("sandrine") !== -1 || (typeof c.isMyPrimaryCalendar === "function" && c.isMyPrimaryCalendar())) {
        result.push({ cal: c, name: c.getName(), mode: "timed_or_block" });
        seen[cid] = true;
      }
    }
  } catch (eAll) {}
  return result;
}

function shouldIncludeEvent(ev, mode) {
  if (mode === "full") return true;
  if (!ev.isAllDayEvent()) return true;
  var t = normalizeText(ev.getTitle());
  return /indispo|cong|vacance|ferme|arret|bloque|repos|maroc/.test(t);
}

function findMatchingEventAcrossCalendars(workCals, targetDate, targetNom, targetTel, eventId, targetMaitre, proOnly) {
  for (var i = 0; i < workCals.length; i++) {
    if (proOnly && workCals[i].mode !== "full") continue;
    var ev = findMatchingEvent(workCals[i].cal, targetDate, targetNom, targetTel, eventId, targetMaitre);
    if (ev) return ev;
  }
  return null;
}

function findConflictAcrossCalendars(workCals, start, end, excludeEventId) {
  for (var i = 0; i < workCals.length; i++) {
    var entry = workCals[i];
    var conflicts = entry.cal.getEvents(start, end);
    for (var j = 0; j < conflicts.length; j++) {
      var ev = conflicts[j];
      if (excludeEventId && ev.getId() === excludeEventId) continue;
      if (!shouldIncludeEvent(ev, entry.mode)) continue;
      return { title: ev.getTitle() || "RDV", calendarName: entry.name };
    }
  }
  return null;
}

function jsonOut(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function doGet(e) {
  try {
    if (e && e.parameter && e.parameter.action === "get_overrides") {
      var props = PropertiesService.getScriptProperties();
      return jsonOut({
        status: "success",
        overrides: loadCategoryOverrides(),
        custom_clients: loadCustomClients(),
        sheet_id: props.getProperty("OVERRIDES_SHEET_ID") || ""
      });
    }

    var workCals = getActiveWorkCalendars();
    if (workCals.length === 0) return jsonOut({ status: "error", message: "Agenda introuvable" });

    var startParam = e && e.parameter && e.parameter.start ? new Date(e.parameter.start) : new Date(2026, 10, 24);
    var endParam = e && e.parameter && e.parameter.end ? new Date(e.parameter.end) : new Date(2027, 2, 1);

    var list = [];
    var seenEvIds = {};
    var calNames = [];

    for (var cIdx = 0; cIdx < workCals.length; cIdx++) {
      var entry = workCals[cIdx];
      calNames.push(entry.name);
      var events = entry.cal.getEvents(startParam, endParam);
      for (var i = 0; i < events.length; i++) {
        var ev = events[i];
        var evId = ev.getId();
        if (seenEvIds[evId]) continue;
        if (!shouldIncludeEvent(ev, entry.mode)) continue;
        seenEvIds[evId] = true;
        list.push({
          id: evId,
          title: ev.getTitle(),
          start: ev.getStartTime().toISOString(),
          end: ev.getEndTime().toISOString(),
          allDay: ev.isAllDayEvent(),
          calendarName: entry.name,
          color: (ev.getColor() || "").toString(),
          created: ev.getDateCreated() ? ev.getDateCreated().toISOString() : "",
          description: ev.getDescription() || ""
        });
      }
    }

    return jsonOut({ status: "success", count: list.length, calendars: calNames, events: list });
  } catch (err) {
    return jsonOut({ status: "error", message: err.toString() });
  }
}

function doPost(e) {
  var lock = LockService.getScriptLock();
  try {
    lock.waitLock(15000);
    var data = JSON.parse(e.postData.contents);

    // 0. ACTION MISE À JOUR CATÉGORIE ANIMAL (PERSISTANCE GOOGLE)
    if (data.action === "update_category") {
      return jsonOut(saveCategoryOverride(
        data.nom_animal || "",
        data.categorie || "B",
        data.race || "",
        data.nom_maitre || ""
      ));
    }

    // 0bis. ACTION CRÉATION NOUVEAU CLIENT (PERSISTANCE GOOGLE + SHEET)
    if (data.action === "save_client") {
      return jsonOut(saveCustomClient(data));
    }

    // 0ter. ACTION REPEINTURE DES ANCIENS RDV BLEUS ("9") ET VERT FONCÉ ("10") EN AVOCAT ("2")
    if (data.action === "recolor_blue_green") {
      var calRec = CalendarApp.getCalendarById(CALENDAR_ID);
      if (!calRec) return jsonOut({ status: "error", message: "Agenda introuvable" });
      var evsRec = calRec.getEvents(new Date(2026, 10, 25), new Date(2027, 2, 1));
      var countRec = 0;
      for (var rIdx = 0; rIdx < evsRec.length; rIdx++) {
        var evR = evsRec[rIdx];
        var col = (evR.getColor() || "").toString();
        if (col === "9" || col === "10") {
          evR.setColor("2");
          countRec++;
        }
      }
      return jsonOut({ status: "success", recolored_count: countRec, message: countRec + " événement(s) repeints en vert avocat (Sauge)." });
    }

    var cal = CalendarApp.getCalendarById(CALENDAR_ID);
    if (!cal) return jsonOut({ status: "error", message: "Agenda introuvable" });
    var workCals = getActiveWorkCalendars();

    // 1. ACTION DE SUPPRESSION RÉELLE D'UN RENDEZ-VOUS ANNULÉ (agendas pro uniquement)
    if (data.action === "delete") {
      var evDel = findMatchingEventAcrossCalendars(workCals, data.date || "", data.nom_animal || "", data.telephone || "", data.eventId || "", data.nom_maitre || "", true);
      if (!evDel) {
        return jsonOut({ status: "not_found", deleted_count: 0, message: "Rendez-vous introuvable dans Google Agenda" });
      }
      var deletedTitle = evDel.getTitle();
      var deletedDesc = evDel.getDescription() || "";
      var deletedStart = evDel.getStartTime().toISOString();
      evDel.deleteEvent();
      return jsonOut({
        status: "success",
        deleted_count: 1,
        title: deletedTitle,
        description: deletedDesc,
        start: deletedStart,
        message: "Supprimé : " + deletedTitle
      });
    }

    // 2. ACTION DE DÉPLACEMENT SÉCURISÉ D'UN RENDEZ-VOUS EXISTANT (agendas pro uniquement)
    if (data.action === "move") {
      var evMove = findMatchingEventAcrossCalendars(workCals, data.old_date || "", data.nom_animal || "", data.telephone || "", data.eventId || "", data.nom_maitre || "", true);
      if (!evMove) {
        return jsonOut({ status: "not_found", message: "Rendez-vous d'origine introuvable pour " + (data.nom_animal || "") });
      }
      var newStart = new Date(data.new_start);
      var newEnd = new Date(data.new_end);
      var moveConflict = findConflictAcrossCalendars(workCals, newStart, newEnd, evMove.getId());
      if (moveConflict) {
        return jsonOut({ status: "conflict", message: "Créneau déjà occupé dans " + moveConflict.calendarName + " par : " + moveConflict.title });
      }
      evMove.setTime(newStart, newEnd);
      var shStr = Utilities.formatDate(newStart, "Europe/Paris", "HH'h'mm");
      var ehStr = Utilities.formatDate(newEnd, "Europe/Paris", "HH'h'mm");
      if (data.new_title) {
        var newTitleStr = data.new_title.toString().trim();
        if (!/^\d{2}h\d{2}/.test(newTitleStr)) {
          newTitleStr = shStr + " à " + ehStr + "\n" + newTitleStr;
        }
        evMove.setTitle(newTitleStr);
      } else {
        // Met à jour le préfixe horaire du titre existant
        var lines = evMove.getTitle().split("\n");
        var labelPart = lines.length > 1 ? lines.slice(1).join("\n") : evMove.getTitle();
        evMove.setTitle(shStr + " à " + ehStr + "\n" + labelPart);
      }
      return jsonOut({
        status: "success",
        eventId: evMove.getId(),
        title: evMove.getTitle(),
        description: evMove.getDescription() || "",
        message: "Rendez-vous déplacé avec succès"
      });
    }

    // 3. ACTION D'INSERTION D'UN RENDEZ-VOUS
    var start = new Date(data.start);
    var end = new Date(data.end);

    var conflict = findConflictAcrossCalendars(workCals, start, end, "");
    if (conflict) {
      return jsonOut({ status: "conflict", message: "Créneau déjà occupé dans " + conflict.calendarName + " par : " + conflict.title });
    }

    var event = cal.createEvent(data.title, start, end, {
      description: data.description || "",
      location: data.location || ""
    });

    // RDV pris par Telegram / Sandrine : garde la couleur par défaut de l'agenda (rose soutenu).
    // RDV pris en ligne sur le site web : Sauge / vert avocat doux ("2").
    if (data.source !== "telegram") {
      event.setColor("2");
    }

    return jsonOut({ status: "success", eventId: event.getId() });

  } catch (err) {
    return jsonOut({ status: "error", message: err.toString() });
  } finally {
    try { lock.releaseLock(); } catch (eLock) {}
  }
}
