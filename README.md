# REWE Lieferung – Home Assistant Integration

Zeigt den Status deiner offenen REWE-Lieferbestellungen als Sensor in Home
Assistant an. Die Integration meldet sich direkt mit deinem REWE-Konto an – SMS,
Mail und Webhook werden nicht mehr gebraucht.

## Was sie liefert

`sensor.rewe_lieferung_status` mit dem Zustand `Keine Lieferung`, `Bestellt`,
`Wird gepackt`, `Eingepackt`, `Unterwegs`, (bei Tracking-Daten auch `Gleich da` /
`Am Haus angekommen`).

Attribute: `order_id`, `order_status`, `status_since`, `time_slot_start`,
`time_slot_end`, `open_orders`, `upcoming`, `poll_interval_s` sowie – sofern
wannkommt.rewe.de Daten liefert – `customers_before`, `expected_arrival_start`,
`expected_arrival_end`, `wannkommt`, `wannkommt_status`, `wannkommt_quelle`.
Während und nach der Lieferung kommen, falls REWE sie liefert, `tipping_url` (Link zum
Trinkgeld-Partner), `tipping_partner` und `tipping_method` (z. B. `PARTNER` oder
`CASH_ONLY` für nur bar) dazu.

Dazu kommen eigene Sensoren, die „unbekannt" anzeigen, solange REWE keinen Wert
liefert:

| Sensor | Quelle |
|---|---|
| Lieferfenster Start / Ende | Bestellung |
| Erwartete Ankunft Start / Ende | wannkommt.rewe.de, ab „Eingepackt" |
| Kund:innen vor mir | wannkommt.rewe.de, ab „Eingepackt" |
| Artikel | Bestellung: Anzahl der Artikel, die Liste steht im Attribut `articles` |

Jeder Eintrag in `articles` hat `name`, `quantity`, `price` (Einzelpreis) und `total`
(beide in Euro). Die Liste wird nicht im Verlauf von Home Assistant gespeichert. Gebühren
wie die Liefergebühr zählen nicht als Artikel.

Ist keine Lieferung geplant, zeigt der Sensor die zuletzt gelieferte Bestellung
(Status z. B. `Geliefert`, mit ihrem Lieferfenster); das Attribut `upcoming` ist dann
`false`. Sobald wieder eine Lieferung ansteht, hat diese Vorrang (`upcoming: true`).
Gab es noch nie eine Bestellung, bleibt es bei `Keine Lieferung`.

## Voraussetzungen

* Home Assistant 2024.11 oder neuer
* Ein REWE-Konto mit Lieferbestellungen

Das für die inoffizielle REWE-Mobile-API nötige Client-Zertifikat ist der
Integration **beigelegt** (`custom_components/rewe_lieferung/rewe_cert/`). Es
stammt aus dem öffentlichen Projekt [korb](https://github.com/yannick-cw/korb)
(BSD-3-Clause, Lizenz liegt unter `rewe_cert/LICENSE` bei) und ist kein
persönliches Zertifikat – deine Identität kommt allein aus dem Login.

Die Nutzung der inoffiziellen Mobile-API ist ein ToS-Graubereich – Nutzung auf
eigene Verantwortung. Falls REWE das Zertifikat sperrt, funktioniert die
Integration nicht mehr, bis ein neues beiliegt.

## Installation über HACS

1. HACS → Integrationen → ⋮ → *Benutzerdefinierte Repositories* → Repository-URL,
   Kategorie **Integration**
2. „REWE Lieferung" installieren, Home Assistant neu starten

## Einrichtung

1. Einstellungen → Geräte & Dienste → Integration hinzufügen → **REWE Lieferung**
2. Postleitzahl eintragen (das Zertifikat liegt bereits bei)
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

## Passende Dashboard-Karte

Für die Anzeige im Dashboard gibt es die dazugehörige
[REWE Lieferung Card](https://github.com/Sierra0098/rewe-lieferung-card): klein als
Kachel in der Übersicht oder groß mit allen Details. Sie findet den Status-Sensor
selbst und wird in HACS als eigenes Repository vom Typ **Dashboard** hinzugefügt. Die
Einrichtung steht im README der Karte.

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
