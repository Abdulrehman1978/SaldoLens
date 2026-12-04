"""Fixed loopback Ollama discovery and ownership-aware startup on Windows."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from threading import RLock, Thread
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, Request

from quality_review import URL, NoRedirect

ENDPOINTS=(URL, *(() if URL.endswith(':11434') else ('http://127.0.0.1:11434',)))


class RuntimeErrorLocal(ValueError):
    def __init__(self, kind, message):
        super().__init__(message);self.kind=kind


def api(endpoint, path, data=None, timeout=.5):
    if endpoint not in ENDPOINTS:raise ValueError('Nur der feste lokale Ollama-Endpunkt ist erlaubt.')
    body=json.dumps(data).encode() if data is not None else None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    with opener.open(Request(endpoint+path,data=body,headers={'Content-Type':'application/json'}),timeout=timeout) as response:
        return json.load(response)


def call(endpoint,path,data=None,timeout=2):
    try:
        value=api(endpoint,path,data,timeout)
        if not isinstance(value,dict):raise ValueError('JSON-Objekt erwartet')
        return value
    except HTTPError as exc:
        exc.close()
        kind='model' if path in ('/api/show','/api/generate') else 'connection'
        message=f'Ollama hat den Modellaufruf abgelehnt (HTTP {exc.code}).' if kind=='model' else f'Ollama-API antwortet nicht wie erwartet (HTTP {exc.code}).'
        raise RuntimeErrorLocal(kind,message) from exc
    except (URLError,OSError) as exc:
        timed_out=isinstance(exc,TimeoutError) or isinstance(getattr(exc,'reason',None),TimeoutError)
        problem=f'Zeitlimit nach {timeout:g} s bei {path} auf {endpoint}.' if timed_out else f'Verbindung zu {endpoint} bei {path} fehlgeschlagen ({type(getattr(exc,"reason",exc)).__name__}).'
        raise RuntimeErrorLocal('model' if timed_out and path in ('/api/generate','/api/show') else 'connection',problem) from exc
    except (ValueError,TypeError) as exc:
        raise RuntimeErrorLocal('model' if path=='/api/generate' else 'connection','Ollama hat keine gültige API-Antwort geliefert.') from exc


def windows_listener(port):
    """Windows loopback refusal can take ~2 s; ask the OS for listening sockets."""
    if sys.platform!='win32':return None
    import ctypes as c
    from ctypes import wintypes as w
    class IPv4(c.Structure):
        _fields_=[(k,w.DWORD) for k in ('state','addr','port','remote_addr','remote_port','pid')]
    class IPv6(c.Structure):
        _fields_=[('addr',c.c_ubyte*16),('scope',w.DWORD),('port',w.DWORD),('remote_addr',c.c_ubyte*16),
                  ('remote_scope',w.DWORD),('remote_port',w.DWORD),('state',w.DWORD),('pid',w.DWORD)]
    try:
        table=c.windll.iphlpapi.GetExtendedTcpTable
        for family,row in ((socket.AF_INET,IPv4),(socket.AF_INET6,IPv6)):
            size=w.DWORD();table(None,c.byref(size),False,family,3,0)  # TCP_TABLE_OWNER_PID_LISTENER.
            if not size.value:return None
            for _ in range(3):
                buf=c.create_string_buffer(size.value)
                code=table(buf,c.byref(size),False,family,3,0)
                if code!=122:break  # Listener list can grow between calls.
            if code:return None
            count=w.DWORD.from_buffer(buf).value;offset=c.sizeof(w.DWORD)
            if any(socket.ntohs(r.port & 65535)==port for r in (row*count).from_buffer(buf,offset)):return True
        return False
    except (AttributeError,OSError,ValueError):return None


def probe(endpoint):
    """An open TCP port, on its own, is not a ready Ollama API."""
    url=urlsplit(endpoint)
    try:
        with socket.create_connection((url.hostname,url.port),timeout=.25):pass
    except OSError as exc:
        refused=isinstance(exc,ConnectionRefusedError) or exc.errno in (errno.ECONNREFUSED,10061) or getattr(exc,'winerror',None)==10061
        if isinstance(exc,TimeoutError) and windows_listener(url.port) is False:refused=True
        return dict(state='off' if refused else 'connection',endpoint=endpoint)
    try:
        version=api(endpoint,'/api/version').get('version')
        tags=api(endpoint,'/api/tags').get('models')
        if isinstance(version,str) and version and isinstance(tags,list):
            return dict(state='ready',endpoint=endpoint,version=version,tags=tags)
    except HTTPError as exc:exc.close()
    except (OSError,ValueError,TypeError,AttributeError):pass
    return dict(state='blocked',endpoint=endpoint)


def discover():
    primary=probe(URL)
    if primary['state']=='ready':return primary
    # The Windows tray app normally listens here. Reuse rather than spawning a rival.
    if sys.platform=='win32' and len(ENDPOINTS)>1:
        native=probe(ENDPOINTS[1])
        if native['state']=='ready':return dict(native,fallback=True)
        if primary['state']=='off' and native['state']=='connection':return native
    return primary


def executable():
    if sys.platform!='win32':return None
    locations=(('LOCALAPPDATA',('Programs','Ollama','ollama.exe')),('ProgramFiles',('Ollama','ollama.exe')))
    for key,parts in locations:
        value=os.environ.get(key)
        if value:
            path=Path(value).joinpath(*parts)
            if path.is_absolute() and path.is_file():return path
    return None


def powershell():
    exe=executable()
    command="& '"+str(exe).replace("'","''")+"' serve" if exe else 'ollama serve'
    return f"$env:OLLAMA_HOST = '{urlsplit(URL).netloc}'; $env:OLLAMA_NO_CLOUD = '1'; {command}"


def endpoint_error(state):
    addr=urlsplit(state['endpoint']).netloc
    if state['state']=='blocked':return RuntimeErrorLocal('connection',f'{addr} ist belegt, antwortet aber nicht als Ollama. Portbelegung prüfen; kein zweiter Dienst wurde gestartet.')
    return RuntimeErrorLocal('connection',f'Verbindung zu Ollama auf {addr} fehlgeschlagen.')


def own_windows_tree(process):
    """Best effort: close only our own Ollama/runner tree if the owner exits."""
    if sys.platform!='win32' or type(process.pid) is not int:return
    import ctypes as c
    from ctypes import wintypes as w
    class Basic(c.Structure):
        _fields_=[('processTime',c.c_longlong),('jobTime',c.c_longlong),('flags',w.DWORD),
                  ('minWS',c.c_size_t),('maxWS',c.c_size_t),('active',w.DWORD),('affinity',c.c_size_t),('priority',w.DWORD),('schedule',w.DWORD)]
    class Limits(c.Structure):
        _fields_=[('basic',Basic),('io',c.c_ulonglong*6),('memory',c.c_size_t*4)]
    kernel=c.WinDLL('kernel32');create=kernel.CreateJobObjectW;create.argtypes=[c.c_void_p,w.LPCWSTR];create.restype=w.HANDLE
    close=kernel.CloseHandle;close.argtypes=[w.HANDLE];close.restype=w.BOOL
    open_process=kernel.OpenProcess;open_process.argtypes=[w.DWORD,w.BOOL,w.DWORD];open_process.restype=w.HANDLE
    assign=kernel.AssignProcessToJobObject;assign.argtypes=[w.HANDLE,w.HANDLE];assign.restype=w.BOOL
    limits=kernel.SetInformationJobObject;limits.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];limits.restype=w.BOOL
    job=create(None,None)
    if not job:return
    target=open_process(0x101,False,process.pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE.
    config=Limits();config.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
    try:
        if target and limits(job,9,c.byref(config),c.sizeof(config)) and assign(job,target):
            process._kontoblick_job=lambda:close(job)
            return
        close(job)
    finally:
        if target:close(target)


def stop(process):
    if process is None:return
    try:
        if process.poll() is None:
            process.terminate()
            try:process.wait(5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
    finally:
        release=vars(process).pop('_kontoblick_job',None)
        if release:release()


def runtime_log(directory,message):
    try:
        with (directory/'ollama.log').open('a',encoding='utf-8') as stream:
            stream.write(f'[{datetime.now(timezone.utc).isoformat()}] SaldoLens: {message}\n')
    except OSError:pass


def launch(directory, cancelled=lambda:False, update=lambda state:None):
    """Return (endpoint, owned process or None). Serialize and recheck launches."""
    directory.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(directory/'ollama-launch.sqlite3',timeout=35)) as guard:
        guard.execute('BEGIN EXCLUSIVE')
        if cancelled():raise InterruptedError
        state=discover()
        if state['state']=='ready':return state['endpoint'],None
        if state['state']!='off':raise endpoint_error(state)
        exe=executable()
        if not exe:raise RuntimeErrorLocal('installation','Keine Ollama-Installation am üblichen Windows-Speicherort gefunden. Wenn Ollama anders installiert ist, starte es manuell.')
        update('starting')
        env=dict(os.environ,OLLAMA_HOST=urlsplit(URL).netloc,OLLAMA_NO_CLOUD='1')
        try:
            with (directory/'ollama.log').open('ab') as log:
                process=subprocess.Popen([str(exe),'serve'],shell=False,env=env,cwd=exe.parent,stdin=subprocess.DEVNULL,
                    stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError as exc:raise RuntimeErrorLocal('startup',f'Ollama konnte nicht gestartet werden ({type(exc).__name__}, Windows-Code {getattr(exc,"winerror",None) or exc.errno}).') from exc
        runtime_log(directory,f'Ollama gestartet, PID {process.pid}, OLLAMA_HOST={env["OLLAMA_HOST"]}, OLLAMA_NO_CLOUD=1')
        try:
            own_windows_tree(process)
            deadline=monotonic()+25
            while monotonic()<deadline:
                if cancelled():raise InterruptedError
                if (code:=process.poll()) is not None:
                    runtime_log(directory,f'Ollama PID {process.pid} vor Bereitschaft beendet, Exit-Code {code}')
                    state=discover()
                    if state['state']=='ready':stop(process);return state['endpoint'],None
                    raise RuntimeErrorLocal('startup',f'Ollama wurde vor API-Bereitschaft beendet (Exit-Code {code}). Port und ollama.log prüfen.')
                state=probe(URL)
                if state['state']=='ready' and process.poll() is None:
                    runtime_log(directory,f'Ollama PID {process.pid}: API auf {URL} bereit');return URL,process
                sleep(.25)
            raise RuntimeErrorLocal('startup','Ollama wurde nicht rechtzeitig bereit. Bitte ollama.log prüfen.')
        except BaseException:
            stop(process);runtime_log(directory,f'Start abgebrochen, PID {process.pid}, Exit-Code {process.returncode}')
            raise


@contextmanager
def runtime(directory,cancelled,update):
    endpoint,process=launch(directory,cancelled,update)
    try:yield endpoint,bool(process)
    finally:stop(process)


class RuntimeControl:
    """Optional explicit start from the dashboard; only this instance's child is stopped."""
    def __init__(self,directory):
        self.directory=directory;self.lock=RLock();self.thread=None;self.process=None;self.error=None;self.closed=False;self.was_ready=False

    def ensure(self,cancelled=lambda:False,update=lambda state:None):
        try:endpoint,process=launch(self.directory,lambda:self.closed or cancelled(),update)
        except RuntimeErrorLocal as exc:
            with self.lock:self.error=str(exc)
            runtime_log(self.directory,f'Start fehlgeschlagen: {exc}')
            raise
        with self.lock:
            if self.closed:
                stop(process);raise InterruptedError
            if process:
                self._record_exit()
                self.process=process
            self.error=None;self.was_ready=True
        return endpoint

    def _record_exit(self):
        if self.process and (code:=self.process.poll()) is not None:
            process=self.process;self.process=None;stop(process)
            self.error=f'Ollama-Prozess PID {process.pid} beendet (Exit-Code {code}).'
            runtime_log(self.directory,self.error)

    def start(self):
        with self.lock:
            if self.closed or self.thread and self.thread.is_alive() or self.process and self.process.poll() is None:return
            self._record_exit();self.error=None
            self.thread=Thread(target=self._start,daemon=True);self.thread.start()

    def _start(self):
        try:
            self.ensure()
        except InterruptedError:pass
        except (RuntimeErrorLocal,OSError,sqlite3.Error) as exc:
            with self.lock:self.error=str(exc) if isinstance(exc,RuntimeErrorLocal) else 'Ollama-Start konnte nicht vorbereitet werden.'

    def status(self,job,service=None):
        from quality_models import model_choices, require_model
        state=discover() if service is None else service
        result={k:v for k,v in state.items() if k!='tags'}
        result.update(command=powershell(),can_start=bool(executable()),configured=URL)
        with self.lock:
            self._record_exit()
            if self.thread and self.thread.is_alive() or job.get('ollama')=='starting' and job['status'] in ('running','pausing'):
                result['state']='starting'
            elif state['state']=='ready':
                self.was_ready=True
                if job.get('ollama')=='loading' and job['status'] in ('running','pausing'):result['state']='loading'
            elif state['state'] in ('blocked','connection'):
                result.update(state='unreachable',error=str(endpoint_error(state)))
            elif self.error:
                result.update(state='unreachable' if self.was_ready else 'error',error=self.error)
            elif self.was_ready:
                result.update(state='unreachable',error='Der zuletzt erreichbare Ollama-Dienst antwortet nicht mehr.')
            elif not result['can_start']:
                result['state']='missing'
            result['can_start']=result['can_start'] and state['state']=='off'
            result['autostart']=result['can_start'] and result['state']=='off'
        tags=state.get('tags',[])
        result['models']=model_choices(tags)
        result['resume_available']=False
        if job.get('resumable'):
            if result['autostart']:result['resume_available']=True
            elif result['state']=='ready':
                try:
                    require_model(tags,job.get('model'),job.get('model_digest'))
                    result['resume_available']=True
                except RuntimeErrorLocal as exc:result['resume_error']=str(exc)
        recommended='qwen3:4b'
        endpoint=result['endpoint'] if state['state']=='ready' else URL
        result['pull_command']=f"$env:OLLAMA_HOST = '{urlsplit(endpoint).netloc}'; ollama pull {recommended}"
        return result

    def require_inference(self,model,digest=None):
        from quality_models import require_model
        service=discover();state=self.status(dict(status='idle'),service)
        if state['autostart']:return
        if state['state']=='ready':
            require_model(service['tags'],model,digest)
            return
        if state['state']=='missing':
            raise RuntimeErrorLocal('installation','Ollama wurde nicht erkannt. Für KI-Prüfungen benötigst du Ollama und ein lokal installiertes Modell.')
        raise RuntimeErrorLocal('connection','Ollama ist noch nicht erreichbar. Bitte Verbindung erneut prüfen oder Ollama lokal starten.')

    def close(self):
        with self.lock:
            self.closed=True;thread=self.thread;process=self.process;self.process=None
        stop(process)
        if process:runtime_log(self.directory,f'SaldoLens beendet eigenen Ollama-Dienst, PID {process.pid}, Exit-Code {process.returncode}')
        if thread and thread.is_alive():thread.join(2)
