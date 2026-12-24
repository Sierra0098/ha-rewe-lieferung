# REWE Lieferung – Home Assistant Integration

Zeigt den Status deiner offenen REWE-Lieferbestellungen als Sensor in Home
Assistant an. Die Integration meldet sich direkt mit deinem REWE-Konto an – SMS,
Mail und Webhook werden nicht mehr gebraucht.

## Was sie liefert

`sensor.rewe_lieferung_status` mit dem Zustand `Keine Lieferung`, `Bestellt`,
`Wird gepackt`, `Eingepackt`, `Unterwegs`, (bei Tracking-Daten auch `Gleich da` /
`Am Haus angekommen`).

Attribute: `order_id`, `order_status`, `status_since`, `time_slot_start`,
`time_slot_end`, `open_orders`, `poll_interval_s` sowie – sofern
wannkommt.rewe.de Daten liefert – `customers_before`, `expected_arrival_start`,
`expected_arrival_end`, `wannkommt`, `wannkommt_status`, `wannkommt_quelle`.

Dazu kommen eigene Sensoren, die „unbekannt" anzeigen, solange REWE keinen Wert
liefert:

| Sensor | Quelle |
|---|---|
| Lieferfenster Start / Ende | Bestellung |
| Erwartete Ankunft Start / Ende | wannkommt.rewe.de, ab „Eingepackt" |
| Kund:innen vor mir | wannkommt.rewe.de, ab „Eingepackt" |

## Voraussetzungen

* Home Assistant 2024.11 oder neuer
* Client-Zertifikat der REWE-Mobile-App für `mobile-clients-api.rewe.de`
  (`cert.pem` = Zertifikat, `key.pem` = privater Schlüssel ohne Passwort). Die Dateien
  sind **nicht** Teil dieser Integration und werden bei der Einrichtung als Text eingefügt.
  Beziehen kannst du sie aus dem öffentlichen Projekt
  [korb](https://github.com/yannick-cw/korb), auf dem Rechner, von dem aus du die
  HA-Oberfläche öffnest:
  ```
  git clone --depth 1 https://github.com/yannick-cw/korb.git /tmp/korb
  ```
  Öffne dann `certs/mobile-clients-api.rewe.de/private.pem` und `private.key` in einem
  Texteditor und füge ihren Inhalt im Einrichtungsdialog in die beiden Felder ein. Eine
  evtl. vorangestellte Zeile `Bag Attributes` darf mit hinein, sie wird entfernt.

  Es ist ein fremdes Zertifikat aus einer inoffiziellen Quelle; die Nutzung der
  inoffiziellen Mobile-API ist ein ToS-Graubereich – Nutzung auf eigene Verantwortung.
  Das Zertifikat selbst darf nie ins Repo (durch `.gitignore` abgedeckt).

## Installation über HACS

1. HACS → Integrationen → ⋮ → *Benutzerdefinierte Repositories* → Repository-URL,
   Kategorie **Integration**
2. „REWE Lieferung" installieren, Home Assistant neu starten

## Einrichtung

1. Einstellungen → Geräte & Dienste → Integration hinzufügen → **REWE Lieferung**
2. Postleitzahl eintragen und den Inhalt von Zertifikat und Schlüssel in die beiden
   Textfelder einfügen (siehe Voraussetzungen). HA schreibt daraus nur für sich lesbare
   Dateien unter `.storage/rewe_lieferung/` und löscht sie beim Entfernen der
   Integration. Sie sind damit auch in HA-Backups enthalten.
3. Anmeldung in zwei Schritten direkt in HA: erst E-Mail und Passwort deines
   REWE-Kontos, dann der Code, den REWE dir per E-Mail schickt. HA übernimmt
   den Browser-Login und speichert nur die Tokens, **nicht** das Passwort.
   Funktioniert der automatische Weg nicht (z. B. Captcha), fragt HA
   stattdessen nach dem manuellen Weg: Link im Browser öffnen, einloggen und
   die fehlgeschlagene Adresse `de.rewe.app://redirect?code=…` aus den
   Entwicklertools (F12 → Netzwerk) einfügen.

Die Anmeldung wird dauerhaft per Refresh-Token erneuert. Läuft sie doch einmal ab,
erscheint in HA eine Mitteilung „REWE Lieferung: Anmeldung erforderlich" und der
Eintrag fragt über **Neu konfigurieren** nach einer neuen Anmeldung (Schritt 3,
wieder E-Mail, Passwort und E-Mail-Code).

## Abfrageintervalle je Status

Einstellungen → Geräte & Dienste → REWE Lieferung → **Konfigurieren**. Für jeden
Status lässt sich das Intervall in Sekunden (mindestens 60) einstellen:

| Einstellung | Standard |
|---|---|
| Keine offene Bestellung (Suche nach neuen Bestellungen) | 1800 |
| Bestellt (vor dem Packen) | 3600 |
| Wird gepackt | 600 |
| Eingepackt | 300 |
| Unterwegs | 120 |

Unbekannte Status verwenden das Intervall von „Bestellt".

## Update von Version 0.0.x (Webhook)

Der alte Eintrag funktioniert nicht weiter. Integration entfernen und neu
hinzufügen, HA zeigt dazu eine Mitteilung. Die MacroDroid-/Kurzbefehl-Weiterleitung wird nicht mehr gebraucht.
Nicht mehr vorhanden sind u. a. Bestellwert, Fahrerposition, Stornierungsgrund und
Statusverlauf. Solange du den alten Eintrag nicht entfernst, kannst du zu 0.0.9
zurückkehren.

## Hinweis zu wannkommt.rewe.de

Ab Status „Eingepackt" fragt die Integration zusätzlich wannkommt.rewe.de
(mit deiner PLZ) nach Kunden vor dir und Ankunftsfenster. Gefunden wird die ID
zuerst als Tracking-Link in den Bestelldaten, sonst wird die Bestellnummer
probiert. Ob REWE dort bei Bestellnummern Daten liefert, ist nicht
garantiert; fehlen sie, bleibt der Sensor bei den Bestelldaten
(`wannkommt: nicht verfügbar`).

Inspiriert von [toelke/rewe-lieferung-home-assistant](https://github.com/toelke/rewe-lieferung-home-assistant),
[LinqLover/wannkommtrewe-calendar](https://github.com/LinqLover/wannkommtrewe-calendar),
[yannick-cw/korb](https://github.com/yannick-cw/korb) und
[ByteSizedMarius/rewerse-engineering](https://github.com/ByteSizedMarius/rewerse-engineering).
