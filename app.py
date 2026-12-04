"""Run the unified local dashboard with: python app.py."""
import argparse
import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from finance import ROOT

STATIC = {'/trash.js': ('trash.js','text/javascript'),'/quality.js': ('quality.js','text/javascript'),'/analytics.js': ('analytics.js','text/javascript'),'/selection.js': ('selection.js', 'text/javascript'), '/': ('index.html', 'text/html'), '/ui.js': ('ui.js', 'text/javascript'), '/style.css': ('style.css', 'text/css')}


class Handler(BaseHTTPRequestHandler):
    # Also applies while reading request headers, before dispatch to a route.
    timeout = 10

    def read_body(self, limit):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('Ungültige Anfragegröße.') from None
        if not 0 < size <= limit:
            raise ValueError('Anfrage leer oder zu groß.')
        try:
            body = self.rfile.read(size)
        except TimeoutError:
            self.close_connection = True
            raise ValueError('Zeitlimit beim Lesen der Anfrage erreicht.') from None
        if len(body) != size:
            raise ValueError('Anfrage unvollständig. Bitte erneut versuchen.')
        return body

    def log_message(self, *args):
        pass

    def send(self, status, body, mime='application/json', attachment=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if attachment:
            self.send_header('Content-Disposition', f'attachment; filename="{attachment}"')
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def json(self, payload, status=200):
        self.send(status, json.dumps(payload, ensure_ascii=False).encode())

    def allowed(self):
        port = self.server.server_port
        hosts = (f'localhost:{port}', f'127.0.0.1:{port}')
        origin = self.headers.get('Origin')
        if self.headers.get('Host') not in hosts or (origin and origin not in [f'http://{h}' for h in hosts]):
            self.json({'error': 'Nur lokaler Zugriff erlaubt.'}, 403)
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path in STATIC:
            name, mime = STATIC[self.path]
            self.send(200, (ROOT / 'web' / name).read_bytes(), mime + '; charset=utf-8')
        else:
            self.json({'error': 'Nicht gefunden.'}, 404)


def main():
    from fresh_import import FRESH_DB
    from review_app import IntegratedHandler, create_empty_ledger, initialize
    from review_storage import daily_backup

    parser = argparse.ArgumentParser(description='SaldoLens – lokales Finanzdashboard')
    parser.add_argument('--init', action='store_true', help='Einmalig einen leeren Prüfbestand anlegen und beenden')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-scan', action='store_true', help=argparse.SUPPRESS)  # Legacy flag; startup never scans.
    args = parser.parse_args()
    if args.init:
        try:
            create_empty_ledger(FRESH_DB)
        except FileExistsError:
            parser.exit(1, 'Der Prüfbestand ist bereits vorhanden. Keine Datei wurde überschrieben.\n')
        except (OSError, sqlite3.Error, ValueError) as exc:
            parser.exit(1, f'SaldoLens konnte den Prüfbestand nicht anlegen: {exc}\n')
        print('Leerer Prüfbestand angelegt. Jetzt mit python app.py starten.')
        return
    if not FRESH_DB.exists() and not FRESH_DB.is_symlink():
        parser.exit(1, 'Prüfbestand fehlt. Nur bei Erstinstallation: python app.py --init. '
                       'Bei einem bisherigen Bestand stattdessen die Sicherung prüfen.\n')
    if not 0 <= args.port <= 65535:
        parser.error('Ungültiger Port. Bitte einen Port von 0 bis 65535 wählen.')
    try:
        archived=initialize(FRESH_DB)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f'SaldoLens nicht gestartet: {exc}\nSicherung prüfen oder wiederherstellen. Kein leerer Prüfbestand wurde angelegt.\n')
    if archived: print(f'Migrationssicherung: {archived}')

    class DashboardServer(HTTPServer):
        next_backup=time.monotonic()+3600
        db_path=FRESH_DB

        def service_actions(self):
            if time.monotonic()<self.next_backup: return
            self.next_backup=time.monotonic()+3600
            try: daily_backup(self.db_path)
            except (OSError, sqlite3.Error, ValueError) as exc:
                print(f'Review-Backup fehlgeschlagen: {exc}', flush=True)

    try:
        server = DashboardServer(('127.0.0.1', args.port), IntegratedHandler)
    except OSError as exc:
        parser.exit(1, f'SaldoLens konnte 127.0.0.1:{args.port} nicht öffnen: {exc}\n'
                       'Bei belegtem Port einen anderen mit --port wählen.\n')
    with server:
        print(f'SaldoLens: http://localhost:{server.server_port}', flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally:
            if hasattr(server,'close_ollama'):
                from quality_assistant import pause_workers
                pause_workers()
                server.close_ollama()


if __name__ == '__main__':
    main()
