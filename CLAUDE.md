# REWE Lieferung – Projektkontext für Claude Code

Custom Integration für Home Assistant (HACS), Domain `rewe_lieferung`, Sprache der
UI/Texte: Deutsch (en als Zweitsprache). Version steht in
`custom_components/rewe_lieferung/manifest.json` (aktuell 0.1.10).

## Zweck
Zeigt den Status offener REWE-Lieferbestellungen als Sensor. Login mit dem
REWE-Konto (kein SMS/Mail/Webhook mehr). Polling-Intervall je Bestellstatus ist in
den Optionen einstellbar.

## Architektur
- `api.py` – ohne HA-Imports: PKCE-Login (`ReweLoginSession`: Passwort, dann Code per
  E-Mail), Token-Refresh, `ReweClient` (Mobile-API mit Client-Zertifikat, Fallback
  auf `curl` bei 403), wannkommt- und Trinkgeld-Abfrage, Hilfsfunktionen.
- `coordinator.py` – holt `orders/history`, wählt die offene Bestellung, liest
  `orders/{id}` (statusTransitions), setzt das Intervall je Status, ergänzt ab
  `pickingCompleted` Daten von wannkommt.rewe.de. Gibt es keine offene Bestellung,
  wird die jüngste gelieferte angezeigt (`upcoming=False`, Idle-Intervall, kein
  wannkommt); eine anstehende Lieferung hat Vorrang. Auth-Fehler -> Mitteilung +
  `ConfigEntryAuthFailed` (Reauth).
- `config_flow.py` – Schritte: user (nur PLZ) -> auth (E-Mail, Passwort)
  -> code (E-Mail-Code) -> Rückfall `auth_manual` (Redirect-URL einfügen). Reauth
  nutzt dieselben Schritte. Options-Flow: Intervalle je Status.
- `sensor.py` – Status-Sensor mit Attributen, dazu Lieferfenster, erwartete Ankunft,
  Kund:innen vor mir und Artikel als eigene Sensoren. Die Artikelliste (`articles`) wird
  nicht im Verlauf gespeichert.
- `__init__.py` – `async_migrate_entry` lehnt Einträge aus 0.0.x mit einer Mitteilung ab
  und lässt sie unverändert (Rückkehr zu 0.0.9 bleibt möglich).

## REWE-API (aus korb / rewerse-engineering und echten Antworten)
- Keycloak: `account.rewe.de/realms/sso`, `client_id=reweios`, PKCE S256, Redirect
  `de.rewe.app://redirect` (fest, nicht änderbar -> kein Rücksprung nach HA möglich).
- API: `https://mobile-clients-api.rewe.de/api/orders/history` und `/orders/{id}`,
  Cloudflare-mTLS mit Client-Zertifikat. Das Zertifikat liegt der Integration bei
  unter `rewe_cert/` (aus yannick-cw/korb, BSD-3, gültig bis 2032). Bearer-Token,
  Header `rd-postcode`, `rd-service-types`.
- Trinkgeld: `GET https://wannkommt.rewe.de/api/trinkgeld/{orderId}?source=WEB` ohne Login,
  Antwort `{action, partner: {name, tippingUrl}}`, `action` PARTNER, CASH_ONLY oder
  CASH_ONLY_EXPIRED. Mit der Bestellnummer einer gelieferten Bestellung geprüft
  (2026-12-26).
- Bestellstatus (`statusTransitions`): open -> inPicking -> pickingCompleted ->
  inDelivery -> delivered. `isOpen` im Verlauf.

- Artikel: `lineItems` je `subOrders` in `/orders/{id}`: `lineItemType`, `productId`,
  `title`, `quantity`, `price`, `totalPrice` (Cent). Gebühren haben keine `productId`.
  Aufbau aus korb übernommen, mit einer echten offenen Bestellung geprüft (2026-12-27):
  `price` mal `quantity` ergibt bei allen Positionen `totalPrice`.

## Verifiziert vs. offen
Verifiziert (echter Account): Token-Login/Refresh, `orders/history` + Details mit
curl und Zertifikat, Statusfolge und Zeitfenster aus gelieferten Bestellungen.
Offen / ungetestet:
1. ERLEDIGT am 2026-12-24: Passwort-Login + E-Mail-Code gegen das echte REWE-Keycloak
   hat in Jons HA funktioniert (automatischer Weg, nicht `auth_manual`). Die
   Cloudflare-Prüfung, die bei einem Abruf aus einem Rechenzentrum kam
   (HTTP 403, `cf-mitigated: challenge`), trat an Jons Heimanschluss also nicht auf.
   Bei Parser-Problemen weiter `parse_login_form` / `parse_code_form` anpassen.
2. `isOpen: true` und `tracking`-Feld bei laufender Lieferung noch nie gesehen.
3. Ob wannkommt.rewe.de mit der Bestellnummer antwortet.
4. ERLEDIGT am 2026-12-26: aiohttp mit dem beigelegten Client-Zertifikat liefert in Jons
   HA echte Bestelldaten (`orders/history` + Details); der curl-Fallback war nicht nötig.
5. In Jons HA laufen Einrichtung, Login und Bestelldaten-Abruf (Stand 2026-12-26; u. a.
   Anzeige der zuletzt gelieferten Bestellung bestätigt). Offen bleiben nur noch die
   wannkommt-Daten einer laufenden Lieferung (Punkte 2, 3) – während einer echten
   Lieferung zu prüfen.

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
