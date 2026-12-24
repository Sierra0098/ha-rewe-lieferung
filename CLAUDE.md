# REWE Lieferung – Projektkontext für Claude Code

Custom Integration für Home Assistant (HACS), Domain `rewe_lieferung`, Sprache der
UI/Texte: Deutsch (en als Zweitsprache). Version steht in
`custom_components/rewe_lieferung/manifest.json` (aktuell 0.1.7).

## Zweck
Zeigt den Status offener REWE-Lieferbestellungen als Sensor. Login mit dem
REWE-Konto (kein SMS/Mail/Webhook mehr). Polling-Intervall je Bestellstatus ist in
den Optionen einstellbar.

## Architektur
- `api.py` – ohne HA-Imports: PKCE-Login (`ReweLoginSession`: Passwort, dann Code per
  E-Mail), Token-Refresh, `ReweClient` (Mobile-API mit Client-Zertifikat, Fallback
  auf `curl` bei 403), wannkommt-Abfrage, Hilfsfunktionen.
- `coordinator.py` – holt `orders/history`, wählt die offene Bestellung, liest
  `orders/{id}` (statusTransitions), setzt das Intervall je Status, ergänzt ab
  `pickingCompleted` Daten von wannkommt.rewe.de. Auth-Fehler -> Mitteilung +
  `ConfigEntryAuthFailed` (Reauth).
- `config_flow.py` – Schritte: user (nur PLZ) -> auth (E-Mail, Passwort)
  -> code (E-Mail-Code) -> Rückfall `auth_manual` (Redirect-URL einfügen). Reauth
  nutzt dieselben Schritte. Options-Flow: Intervalle je Status.
- `sensor.py` – Status-Sensor mit Attributen, dazu Lieferfenster, erwartete Ankunft und
  Kund:innen vor mir als eigene Sensoren.
- `__init__.py` – `async_migrate_entry` lehnt Einträge aus 0.0.x mit einer Mitteilung ab
  und lässt sie unverändert (Rückkehr zu 0.0.9 bleibt möglich).

## REWE-API (aus korb / rewerse-engineering und echten Antworten)
- Keycloak: `account.rewe.de/realms/sso`, `client_id=reweios`, PKCE S256, Redirect
  `de.rewe.app://redirect` (fest, nicht änderbar -> kein Rücksprung nach HA möglich).
- API: `https://mobile-clients-api.rewe.de/api/orders/history` und `/orders/{id}`,
  Cloudflare-mTLS mit Client-Zertifikat. Das Zertifikat liegt der Integration bei
  unter `rewe_cert/` (aus yannick-cw/korb, BSD-3, gültig bis 2032). Bearer-Token,
  Header `rd-postcode`, `rd-service-types`.
- Bestellstatus (`statusTransitions`): open -> inPicking -> pickingCompleted ->
  inDelivery -> delivered. `isOpen` im Verlauf.

## Verifiziert vs. offen
Verifiziert (echter Account): Token-Login/Refresh, `orders/history` + Details mit
curl und Zertifikat, Statusfolge und Zeitfenster aus gelieferten Bestellungen.
Offen / ungetestet:
1. Passwort-Login + E-Mail-Code-Formular gegen das echte REWE-Keycloak (nur gegen
   Mock getestet; Feldnamen/Captcha unbekannt). Fehlerfall -> Parser in
   `parse_login_form` / `parse_code_form` anpassen. Am 2026-12-24 antwortete die
   Login-Seite einem Abruf aus einem Rechenzentrum mit einer Cloudflare-Prüfung
   (HTTP 403, `cf-mitigated: challenge`). Von einem Heimanschluss ungeprüft. Kommt sie
   auch dort, bleibt nur der manuelle Weg (`auth_manual`).
2. `isOpen: true` und `tracking`-Feld bei laufender Lieferung noch nie gesehen.
3. Ob wannkommt.rewe.de mit der Bestellnummer antwortet.
4. Ob aiohttp mit Client-Zertifikat von Cloudflare akzeptiert wird (sonst curl-Fallback).
5. Ganze HA-Integration noch nicht in Jons HA gelaufen (nur Tests mit dem
   HA-Testpaket und nachgestellten REWE-Antworten).

## Tests
- `tests/test_api.py` – ohne Home Assistant, nur `aiohttp` und `pytest`: Login gegen ein
  lokales Fake-Keycloak, Token-Refresh, Bestellauswahl.
- `tests/test_integration.py` – mit `pytest-homeassistant-custom-component` (sonst
  übersprungen): Config-Flow, Reauth, Migration, Sensoren.
- Ausführen: `pip install -r requirements_test.txt && pytest`
- Nur erfundene Daten verwenden, keine echten Bestelldaten oder Tokens.

## Regeln
- Keine Passwörter, Tokens oder echte Bestelldaten committen oder loggen. Ausnahme:
  das beigelegte REWE-Client-Zertifikat unter `rewe_cert/` (öffentlich aus korb, BSD-3,
  mit Lizenz/Attribution). KEINE persönlichen Schlüssel oder echte Tokens committen;
  `.gitignore` sperrt `*.pem`/`*.key` außer diesem beigelegten Zertifikat.
- Alle Dateien vollständig liefern, nicht nur Diffs; Jon testet in echtem HA.
- Releases: Version in manifest.json erhöhen, Tag `vX.Y.Z` setzen (HACS).
