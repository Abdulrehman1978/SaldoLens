# Beiträge zu SaldoLens

Kleine, nachvollziehbare Änderungen sind willkommen. Beschreibe im Pull Request das beobachtete Verhalten, die Änderung und die durchgeführten Tests. Nutze einen kurzen Branch oder für externe Beiträge einen Fork. Deutsch ist die Hauptsprache; Englisch ist für Beiträge ebenfalls willkommen.

## Lokal testen

Unter Windows mit Python 3.14; zusätzliche Python-Pakete sind nicht nötig. Der CI-Check **Windows / Python 3.14** läuft bei Pull Requests gegen `main` und nach Änderungen auf `main`. Dieselben schnellen Tests kannst du lokal ohne Browser und Ollama ausführen:

```powershell
py -3.14 -m compileall -q .
py -3.14 -B -c "from pathlib import Path; import unittest; modules = sorted(p.stem for p in Path('.').glob('test_*.py') if not p.stem.endswith('_browser')); unittest.main(module=None, argv=['unittest', *modules])"
```

Optional: `py -3.14 -B -m unittest test_review_browser test_analytics_browser test_quality_browser test_trash_browser`. Die Browser-Tests benötigen Chrome; bei Bedarf `CHROME_BIN` auf die ausführbare Datei setzen. Der Finanzaudit läuft in der Testsuite gegen synthetische Quellen. Beim separaten Audit in Tests immer temporäre, synthetische Pfade über `--db` und `--sources` wählen, nicht die produktiven Standardpfade.

## Daten und Rechte

- Keine Original-CSV, Datenbankdateien, Backups, Audit- oder KI-Protokolle, Zugangsdaten oder echten Screenshots anhängen oder einchecken. Generiere Fixtures mit künstlichen Feldern und Kontokennungen; nur Namen zu schwärzen reicht nicht.
- Änderungen am Import sollten Format-Erkennung, Fehlerfälle, Wiederimport und Überlappungen mit synthetischen Testdaten abdecken. Erweitere die bestehende Logik, statt privaten Beispielbestand vorauszusetzen.
- Reiche nur Inhalte ein, die du unter der [MIT-Lizenz](LICENSE) beitragen darfst. Bestehende fremde Lizenz- und Copyright-Hinweise bleiben erhalten.
- Sicherheitsprobleme bitte nicht als öffentliches Issue melden; siehe [SECURITY.md](SECURITY.md).
