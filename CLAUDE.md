# REWE Lieferung – Projektkontext für Claude Code

Custom Integration für Home Assistant (HACS), Domain `rewe_lieferung`, Sprache der
UI/Texte: Deutsch (en als Zweitsprache). Version steht in
`custom_components/rewe_lieferung/manifest.json` (aktuell 0.1.2).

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
- `config_flow.py` – Schritte: user (PLZ, cert/key-Pfade) -> auth (E-Mail, Passwort)
  -> code (E-Mail-Code) -> Rückfall `auth_manual` (Redirect-URL einfügen). Reauth
  nutzt dieselben Schritte. Options-Flow: Intervalle je Status.
- `sensor.py` – ein Status-Sensor mit Attributen.

## REWE-API (aus korb / rewerse-engineering und echten Antworten)
- Keycloak: `account.rewe.de/realms/sso`, `client_id=reweios`, PKCE S256, Redirect
  `de.rewe.app://redirect` (fest, nicht änderbar -> kein Rücksprung nach HA möglich).
- API: `https://mobile-clients-api.rewe.de/api/orders/history` und `/orders/{id}`,
  Cloudflare-mTLS mit Client-Zertifikat (cert.pem/key.pem, vom Nutzer bereitgestellt,
  NIE ins Repo), Bearer-Token, Header `rd-postcode`, `rd-service-types`.
- Bestellstatus (`statusTransitions`): open -> inPicking -> pickingCompleted ->
  inDelivery -> delivered. `isOpen` im Verlauf.

## Verifiziert vs. offen
Verifiziert (echter Account): Token-Login/Refresh, `orders/history` + Details mit
curl und Zertifikat, Statusfolge und Zeitfenster aus gelieferten Bestellungen.
Offen / ungetestet:
1. Passwort-Login + E-Mail-Code-Formular gegen das echte REWE-Keycloak (nur gegen
   Mock getestet; Feldnamen/Captcha unbekannt). Fehlerfall -> Parser in
   `parse_login_form` / `parse_code_form` anpassen.
2. `isOpen: true` und `tracking`-Feld bei laufender Lieferung noch nie gesehen.
3. Ob wannkommt.rewe.de mit der Bestellnummer antwortet.
4. Ob aiohttp mit Client-Zertifikat von Cloudflare akzeptiert wird (sonst curl-Fallback).
5. Ganze HA-Integration noch nicht in echtem HA gelaufen (nur Stub-Tests).

## Tests
Es gab Mock-Tests (Token-Refresh, Login-Ablauf mit lokalem Fake-Keycloak, Coordinator
mit echten Bestelldaten). Sie sind nicht im Repo. Beim Weiterarbeiten neu anlegen unter
`tests/` (ohne Home Assistant lauffähig, `aiohttp` genügt) und keine echten
Bestelldaten oder Tokens darin ablegen.

## Regeln
- Keine Passwörter, Tokens, Zertifikate oder echte Bestelldaten committen oder loggen.
- Alle Dateien vollständig liefern, nicht nur Diffs; Jon testet in echtem HA.
- Releases: Version in manifest.json erhöhen, Tag `vX.Y.Z` setzen (HACS).
