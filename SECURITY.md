# Sicherheit

SaldoLens ist eine lokale Einzelplatzanwendung für einen vertrauenswürdigen Windows-Rechner. Der Server lauscht auf `127.0.0.1`. Host-, Origin- und Request-Token-Prüfungen erschweren Zugriffe durch fremde Webseiten; sie ersetzen keine Benutzeranmeldung. Andere lokale Prozesse können insbesondere Finanzdaten und Backups abrufen. Stelle die Anwendung nicht per LAN, Portweiterleitung, Reverse Proxy oder öffentlichem Hosting bereit.

SQLite-Dateien, Originalimporte, Backups, Auditberichte und KI-Artefakte können Finanz- und Personendaten enthalten und sind nicht verschlüsselt. Schütze den Arbeitsordner und exportierte Kopien über lokale Dateirechte und ggf. Geräteverschlüsselung. Der Papierkorb löscht keine Rohdaten. Ein separat gestarteter Ollama-Dienst ist nur so lokal wie seine eigene Konfiguration; bereinigte KI-Eingaben können weiterhin personenbezogen sein.

## Schwachstelle melden

Nutze nach Veröffentlichung im GitHub-Repository **Security → Report a vulnerability** (private Meldung). Falls der Kanal noch nicht verfügbar ist, warte auf einen vertraulichen Meldeweg oder kontaktiere den Maintainer privat; poste keine Details als öffentliches Issue. Nenne betroffene Version, Verhalten und Auswirkungen. Verwende nur synthetische Beispiele. Hänge keine Bankexporte, Datenbanken, Zugangsdaten, KI-Logs oder Screenshots mit echten Daten an.
