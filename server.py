#!/usr/bin/env python3
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import hashlib, os, http.client
import json, urllib.request, urllib.error, threading, signal, time, uuid
from backend import engine, llama_client, llama_continuation, llama_options, llama_profiles, settings, voice_capture, chat_history, chat_tools, context_memory, image_generation, image_settings, reasoning, shell_tool, mobile_access, chat_sync, engine_updates, token_stats, gallery, html_edit, exa, model_catalog
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent / 'web'
preview_slots=threading.BoundedSemaphore(3)
HOST, PORT = '127.0.0.1', 8765
config = settings.load()
state_lock = threading.RLock()
active_requests = 0
loading = False
image_busy = False
process = None
IDLE_TIMEOUT = 15 * 60
last_activity = time.monotonic()
sleeping = True
first_wake = True

def read_model_stream(response):
    """Distinguish upstream read failures from a disconnected browser."""
    stream=iter(response)
    while True:
        try:line=next(stream)
        except StopIteration:return
        except (OSError,http.client.HTTPException) as e:
            raise RuntimeError('Model connection failed while streaming.') from e
        yield line

def stop_engine(p):
    try:
        if p is not None and p.poll() is None:
            p.terminate()
            try: p.wait(timeout=10)
            except Exception:
                p.kill()
                p.wait()
    finally:
        llama_continuation.release(p)

def unload_model(*, after_inactivity=False):
    global process, sleeping, loading
    with state_lock:
        if loading or active_requests or image_busy or voice_capture.session or shell_tool.sessions:
            return 'busy'
        if process is None or process.poll() is not None:
            return 'sleeping'
        if after_inactivity and time.monotonic()-last_activity < IDLE_TIMEOUT:
            return 'loaded'
        loading = True
        child=process
    try:
        stop_engine(child)
        with state_lock:
            process = None
            engine.clear_active()
            sleeping = True
        return 'unloaded'
    finally:
        with state_lock:
            loading = False

def unload_if_idle():
    unloaded=unload_model(after_inactivity=True)=='unloaded'
    if unloaded:print('Chat model unloaded after inactivity.', flush=True)
    return unloaded

def idle_loop():
    while True:
        time.sleep(1)
        try:
            unload_if_idle()
        except Exception as e:
            print('Idle unload failed:', e, flush=True)

def settings_info():
    version = engine.current()
    try:
        options=llama_options.catalog(version)
        catalog_error=None if options else 'The llama.cpp options are unavailable until the engine is installed.'
    except RuntimeError as error:
        options=[]
        catalog_error=str(error)
    try:
        saved_profiles=llama_profiles.summaries(settings.ROOT)
        saved_profiles_error=None
    except (OSError,ValueError) as error:
        saved_profiles=[]
        saved_profiles_error=str(error)
    return {'config': config, 'defaults': settings.DEFAULTS,
            'runtime': sorted(settings.RUNTIME),
            'version': version.name if version else None,
            'profile': engine.active_profile,
            'advanced_options':options,'advanced_error':catalog_error,
            'saved_profiles':saved_profiles,'saved_profiles_error':saved_profiles_error,
            'loading': loading}

def model_selection(data):
    selected=data.get('catalog_model','')
    configured=data.get('model','')
    if settings.advanced_enabled(data):
        overrides=data['advanced']['overrides']
        configured=(llama_options.value(overrides,'--model') or (engine.active_properties or {}).get('model_path') or '')
    path=Path(selected or configured)
    shard=llama_profiles.SPLIT_GGUF.fullmatch(path.name)
    return {'folder':bool(data.get('models_directory')),'selected':selected,
            'name':shard[1] if shard else path.stem}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        if self.path=='/api/health':
            self.send_header('X-Quantru-Model-Revision',reasoning.revision(config))
        super().end_headers()

    def json_response(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def saved_llama_profiles(self):
        origin=self.headers.get('Origin')
        if not self.is_desktop() or (origin and origin!=f'http://{self.headers.get("Host")}'):
            return self.json_response(403,{'error':'Desktop authorization required.'})
        if self.headers.get_content_type()!='application/json':
            return self.json_response(415,{'error':'Expected JSON'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=524288:raise ValueError('Invalid payload size')
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict):raise ValueError('Invalid profile request')
            action=data.get('action')
            if action not in ('create','load','rename','delete'):raise ValueError('Unknown profile operation')
            overrides=None
            if action=='create':
                options=llama_options.catalog(engine.current())
                if not options:raise ValueError('The llama.cpp options are unavailable until the engine is installed.')
                overrides=llama_options.validate_overrides(data.get('overrides'),options)
            result=llama_profiles.manage(settings.ROOT,action,profile_id=data.get('id'),name=data.get('name'),overrides=overrides)
        except (ValueError,TypeError,OSError,RuntimeError) as error:
            return self.json_response(400,{'error':str(error)})
        return self.json_response(200,result)

    def apply_settings(self,*,select_model=False):
        origin = self.headers.get('Origin')
        if origin and origin != f'http://{self.headers.get("Host")}':
            return self.json_response(403, {'error':'Origin not allowed'})
        if self.headers.get_content_type() != 'application/json':
            return self.json_response(415, {'error':'Expected JSON'})
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= 524288: raise ValueError('Invalid payload size')
            updates = json.loads(self.rfile.read(length))
            if select_model and (not isinstance(updates,dict) or updates.keys()!={'model'}):
                raise ValueError('Invalid model selection.')
        except (ValueError, TypeError, OSError) as e:
            return self.json_response(400, {'error':str(e)})
        make_candidate=(lambda old:settings.catalog_candidate(old,updates['model'])) if select_model else (
            lambda old:settings.profile_candidate(old,updates))
        return self.change_llama_settings(make_candidate,select_model=select_model)

    def change_llama_settings(self,make_candidate,*,select_model):
        global config, loading, process, sleeping, last_activity
        def report():
            if config.get('models_directory')!=old.get('models_directory'):
                model_catalog.preload(config['models_directory'])
            return model_selection(config) if select_model else settings_info()
        with state_lock:
            if loading or active_requests or image_busy or voice_capture.session:
                return self.json_response(409, {'error':'Wait until generation or loading finishes.'})
            old = config
            try:
                candidate=make_candidate(old)
                changed = {k for k in candidate if candidate[k] != old.get(k)}
                folder_only=changed=={'models_directory'}
                if settings.advanced_enabled(candidate) and not folder_only:
                    options=llama_options.catalog(engine.current())
                    if not options:raise ValueError('The llama.cpp options are unavailable until the engine is installed.')
                    overrides=llama_options.validate_overrides(candidate['advanced']['overrides'],options)
                    runtime=settings.with_catalog_model(candidate)
                    llama_client.from_overrides(settings.advanced_overrides(runtime),os.environ,engine.ROOT)
                    if missing:=settings.missing_paths(candidate):
                        raise ValueError('Model files unavailable: '+', '.join(missing))
                    candidate['advanced']['overrides']=overrides
            except (ValueError,TypeError,OSError,RuntimeError) as error:
                return self.json_response(400, {'error':str(error)})
            named_profile=(not select_model and settings.advanced_enabled(candidate) and 'profile_id' in candidate['advanced']
                           and not folder_only)
            restart = bool(changed - settings.RUNTIME or named_profile)
            if not restart or sleeping:
                try:
                    config = settings.save(candidate,check_files=not folder_only)
                    return self.json_response(200,report())
                except ValueError as e:
                    return self.json_response(400,{'error':str(e)})
                except OSError as e:
                    return self.json_response(500, {'error':str(e)})
            if not settings.configured(candidate):
                try:
                    config = settings.save(candidate)
                    stop_engine(process)
                    process = None
                    engine.clear_active()
                    sleeping = True
                    return self.json_response(200,report())
                except ValueError as e:
                    return self.json_response(400,{'error':str(e)})
                except OSError as e:
                    return self.json_response(500, {'error':str(e)})
            loading = True
            sleeping = False
        try:
            stop_engine(process)
            process = engine.start(candidate, check_updates=False)
            config = settings.save(candidate)
            result = 200, None
        except Exception as e:
            try:
                stop_engine(process)
                process = engine.start(old, check_updates=False)
                config = old
                result = 400, {'error':f'Configuration rejected; previous settings restored. {e}'}
            except Exception as rollback:
                process=None
                sleeping=True
                engine.clear_active()
                result = 500, {'error':f'Load failed; rollback failed: {rollback}'}
        finally:
            with state_lock:
                loading = False
                last_activity = time.monotonic()
        if result[0] == 200: result = 200, report()
        return self.json_response(*result)

    def apply_image_settings(self):
        origin=self.headers.get('Origin')
        if origin and origin!=f'http://{self.headers.get("Host")}':
            return self.json_response(403,{'error':'Origin not allowed'})
        if self.headers.get_content_type()!='application/json':
            return self.json_response(415,{'error':'Expected JSON'})
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=65536:raise ValueError('Invalid payload size.')
            candidate=json.loads(self.rfile.read(size))
            with state_lock:
                if loading or active_requests or voice_capture.session:
                    return self.json_response(409,{'error':'Wait until generation or loading finishes.'})
                result=image_settings.save(candidate)
            return self.json_response(200,{'config':result,'defaults':image_settings.DEFAULTS,'runtime':list(result),'loading':False})
        except (ValueError,TypeError,OSError) as e:
            return self.json_response(400,{'error':str(e)})

    def voice_request(self):
        global active_requests, last_activity
        origin = self.headers.get('Origin')
        if origin and origin != f'http://{self.headers.get("Host")}':
            return self.json_response(403, {'error':'Origin not allowed'})
        if self.headers.get_content_type() != 'application/json':
            return self.json_response(415, {'error':'Expected JSON'})
        op = self.path.rsplit('/',1)[-1]
        if op not in ('start','push','finish','cancel'):
            return self.json_response(404, {'error':'Unknown operation'})
        registered = False
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= 350000: raise ValueError('Invalid payload size')
            data = json.loads(self.rfile.read(length))
            if op in ('start','finish'):
                with state_lock:
                    if loading or active_requests:
                        raise RuntimeError('Wait for the model to become idle.')
                    active_requests += 1
                    registered = True
            result = voice_capture.handle(op,data)
            return self.json_response(200,result)
        except (ValueError, KeyError, RuntimeError, OSError) as e:
            return self.json_response(400, {'error':str(e)})
        finally:
            if registered:
                with state_lock:
                    active_requests -= 1
                    last_activity = time.monotonic()

    def is_desktop(self):
        return self.connection.getsockname()[0]=='127.0.0.1' and self.client_address[0]=='127.0.0.1'

    def request_allowed(self):
        # Trust the actual listener and peer, never merely a claimed Host.
        host=self.headers.get('Host','')
        if self.is_desktop():
            if host in ('127.0.0.1:8765','localhost:8765'):return True
            self.send_error(403);return False
        if host!=f'{mobile_access.ADDRESS}:8765' or not mobile_access.allowed_peer(self.client_address[0]):
            self.send_error(403);return False
        path=urlparse(self.path)
        if self.command=='GET' and path.path=='/pair':
            data=mobile_access.enroll(parse_qs(path.query).get('token',[''])[0],self.headers.get('Cookie'),self.client_address[0],self.headers.get('User-Agent',''))
            if data:
                self.send_response(303)
                self.send_header('Location','/')
                self.send_header('Set-Cookie',mobile_access.cookie(data))
                self.end_headers()
            else:self.send_error(403,'Pairing expired or revoked. Scan a new QR code.')
            return False
        if not mobile_access.authorized(self.headers.get('Cookie')):
            self.send_error(403,'Scan the QR code in Quantru on your computer.')
            return False
        if self.command=='POST':
            if self.headers.get('Origin')!='http://'+host or self.headers.get_content_type()!='application/json':
                self.send_error(403);return False
            allowed=path.path in ('/v1/chat/completions','/api/chats/begin','/api/chats/finish','/api/chats/delete','/api/chats/rename','/api/chats/html-diagnostics','/api/shell/stop','/api/models/selection')
        else:
            allowed=(path.path in ('/','/index.html','/__version','/api/health','/api/reasoning','/api/image/status','/api/voice/status','/api/chats','/api/chats/page','/api/chats/content','/api/chats/media','/api/chats/generated-image','/api/chats/viewed-image','/api/chats/sync','/api/mobile/heartbeat','/api/models/catalog') or
                (not path.path.startswith('/api/') and self.static_allowed(path.path)))
        if not allowed:self.send_error(403)
        return allowed

    def static_allowed(self,path):
        from urllib.parse import unquote
        rel=unquote(path).lstrip('/')
        try:
            file=(ROOT/rel).resolve()
            return file.is_relative_to(ROOT) and file.is_file() and file.suffix.lower() in ('.js','.css','.svg','.png','.woff','.woff2','.ttf','.map')
        except (OSError,ValueError):return False

    def do_HEAD(self):
        if self.request_allowed():super().do_HEAD()

    def do_POST(self):
        global active_requests, image_busy, process, loading, sleeping, last_activity, first_wake
        if not self.request_allowed():return
        if self.path=='/api/model/unload':
            if not self.local_shell_request():return self.json_response(403,{'error':'Desktop authorization required.'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1024:raise ValueError('Invalid unload request.')
                self.rfile.read(n)
                status=unload_model()
            except ValueError as error:return self.json_response(400,{'error':str(error)})
            except (OSError,RuntimeError) as error:
                print('Manual unload failed:',error,flush=True)
                return self.json_response(500,{'error':'Could not unload the chat model.'})
            if status=='busy':return self.json_response(409,{'error':'Wait until the current request or model loading finishes.'})
            return self.json_response(200,{'status':status})
        if self.path in ('/api/mobile/pair','/api/mobile/revoke'):
            if not self.local_shell_request():return self.json_response(403,{'error':'Desktop authorization required.'})
            # Drain the JSON body before closing the request.
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<=n<=1024:raise ValueError('Invalid request.')
                self.rfile.read(n)
                if self.path.endswith('/revoke'):
                    mobile_access.revoke()
                    return self.json_response(200,{'status':'revoked'})
                if not getattr(self.server,'lan_available',False):raise ValueError('Local network listener unavailable. Restart Quantru after connecting to Wi-Fi.')
                return self.json_response(200,mobile_access.pair())
            except (OSError,ValueError,RuntimeError) as e:return self.json_response(400,{'error':str(e)})
        if self.path=='/api/shell/stop':
            if not self.shell_request_allowed():return self.json_response(403,{'error':'Shell authorization required.'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1024:raise ValueError('Invalid request.')
                shell_tool.stop(json.loads(self.rfile.read(n))['id'])
                return self.json_response(200,{'status':'stopping'})
            except (ValueError,TypeError,KeyError) as e:return self.json_response(400,{'error':str(e)})
        if self.path.startswith('/api/chats/'):
            origin=self.headers.get('Origin')
            if origin and origin!=f'http://{self.headers.get("Host")}':
                return self.json_response(403,{'error':'Origin not allowed'})
            if self.path=='/api/chats/html-diagnostics' and not origin:
                return self.json_response(403,{'error':'Origin required'})
            try:
                if self.headers.get_content_type()!='application/json': raise ValueError('Expected JSON')
                n=int(self.headers.get('Content-Length','0'))
                maximum=16*1024 if self.path=='/api/chats/html-diagnostics' else 64*1024*1024
                if not 0<n<=maximum: raise ValueError('Message too large')
                result=chat_history.mutate(self.path.rsplit('/',1)[-1],json.loads(self.rfile.read(n)))
                return self.json_response(200,result)
            except (ValueError,KeyError,TypeError,OSError) as e:
                return self.json_response(400,{'error':str(e)})
        if self.path.startswith('/api/voice/'): 
            return self.voice_request()
        if self.path == '/api/image/settings':
            return self.apply_image_settings()
        if self.path == '/api/settings/profiles':
            return self.saved_llama_profiles()
        if self.path == '/api/models/selection':
            return self.apply_settings(select_model=True)
        if self.path == '/api/settings':
            return self.apply_settings()
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        with state_lock:
            if loading or image_busy or shell_tool.sessions or voice_capture.session:
                return self.json_response(503, {'error':{'message':'Model is busy or loading.'}})
            if not settings.configured(config):
                return self.json_response(409, {'error':{'message':'Choose a chat model in llama.cpp settings first.'}})
            wake = sleeping or process is None or process.poll() is not None
            if wake:
                missing=settings.missing_paths(config)
                if missing:
                    return self.json_response(409, {'error':{'message':'Model files unavailable. Update their paths in llama.cpp settings.'}})
                loading = True
            active_requests += 1
            current_config = dict(config)
        try:
            if wake:
                try:
                    process = engine.start(current_config, check_updates=first_wake)
                    first_wake = False
                except Exception as e:
                    print('Model wake failed:', e, flush=True)
                    return self.json_response(503, {'error':{'message':'Unable to load the chat model. Retry the message.'}})
                else:
                    with state_lock:
                        sleeping = False
                finally:
                    with state_lock:
                        loading = False
            self.proxy_chat(current_config)
        finally:
            with state_lock:
                active_requests -= 1
                last_activity = time.monotonic()

    def local_shell_request(self):
        host=self.headers.get('Host','')
        return (self.is_desktop() and host in ('127.0.0.1:8765','localhost:8765') and
                self.headers.get('Origin')=='http://'+host and
                self.headers.get_content_type()=='application/json')

    def shell_request_allowed(self):
        if self.is_desktop():return self.local_shell_request()
        host=self.headers.get('Host','')
        return (host==f'{mobile_access.ADDRESS}:8765' and
                mobile_access.allowed_peer(self.client_address[0]) and
                mobile_access.authorized(self.headers.get('Cookie')) and
                self.headers.get('Origin')=='http://'+host and
                self.headers.get_content_type()=='application/json')

    def model_conversation(self):
        return llama_continuation.for_chat(process,engine.connection(),getattr(self,'live_chat',None))

    @contextmanager
    def model_round(self,payload,timeout):
        conversation=self.model_conversation()
        first_round=getattr(self,'tool_mode_pending',False)
        prompt=getattr(self,'tool_prompt',None)
        if conversation is not None:
            request=conversation.open('/v1/chat/completions',payload,timeout=timeout,tool_prompt=prompt,
                                       turn=getattr(self,'conversation_turn',None))
        else:
            instructions=prompt.legacy(bool(payload.get('tools'))) if prompt else None
            if instructions:
                payload={**payload,'messages':chat_tools.add_turn_instructions(payload['messages'],instructions)}
            request=llama_client.endpoint(engine.connection()).open('/v1/chat/completions',payload,timeout=timeout)
        with request as response:
            if first_round:
                chat_tools.record_delivered_mode(self.live_chat,prompt.modes)
                self.tool_mode_pending=False
                self.tool_prompt=prompt.without_notices()
            yield response

    def context_counter(self,kwargs):
        return context_memory.Engine(engine.connection(),kwargs,conversation=self.model_conversation(),
                                     tool_prompt=getattr(self,'tool_prompt',None))

    def proxy_chat(self, current_config):
        shell_id=None
        session=None
        live_chat=None
        owner=None
        headers_sent=False
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=64*1024*1024:raise ValueError('Invalid request size.')
            payload = json.loads(self.rfile.read(n))
            archive=payload.pop('archive',None)
            owner=payload.pop('generation_id',None)
            if archive is not None and owner is not None:
                chat_history.claim_generation(archive['chat'],archive['seq'],owner)
                live_chat=archive['chat']
                self.live_chat=live_chat
            html_source,html_repair,html_version=chat_history.html_edit_job(live_chat,archive['seq']) if live_chat else (None,None,None)
            modes=payload.pop('tool_modes',None)
            explicit_modes=modes is not None
            image_permission=payload.pop('image_tool',None)
            effort=payload.pop('reasoning_level',None)
            client_revision=payload.pop('model_revision',None)
            if client_revision is not None and client_revision!=reasoning.revision(current_config):effort='default'
            allow_shell=payload.pop('shell_tool',False)
            requested_id=payload.pop('shell_request_id',None)
            payload.pop('html_reply_language',None)
            if not self.is_desktop():
                if archive is None:raise ValueError('Archived chat required.')
                payload={k:v for k,v in payload.items() if k=='stream'}
            if type(allow_shell) is not bool:raise ValueError('Invalid shell permission.')
            if image_permission is not None and type(image_permission) is not bool:
                raise ValueError('Invalid image tool permission.')
            if modes is not None and (not isinstance(modes,list) or len(modes)>len(chat_tools.ORDER)
                    or any(mode not in chat_tools.ORDER for mode in modes) or len(set(modes))!=len(modes)):
                raise ValueError('Invalid chat tools selection.')
            if modes is None:
                modes=[mode for mode,enabled in (('image',image_permission),('shell',allow_shell)) if enabled]
            if modes and live_chat is None:raise ValueError('Chat tools require a saved conversation.')
            allow_web,allow_image,allow_shell=(mode in modes for mode in ('web','image','shell'))
            if 'pencil' in modes and html_source is None:
                raise ValueError('Select an HTML block using its pencil button.')
            if allow_shell:
                if archive is None or not self.shell_request_allowed():
                    chat_sync.event(live_chat,{'error':'Local shell authorization required.'})
                    return self.json_response(403,{'error':{'message':'Local shell authorization required.'}})
                with state_lock:
                    if active_requests!=1:raise ValueError('Wait until other requests finish.')
                    session=shell_tool.register(requested_id)
                    shell_id=requested_id
            if settings.advanced_enabled(current_config):
                current_config=engine.effective_config(current_config)
            else:
                current_config=settings.with_catalog_model(current_config)
                for key in ('temperature','top_k','top_p','min_p','repeat_penalty','presence_penalty','frequency_penalty','seed'):
                    payload.setdefault(key,current_config[key])
                if current_config['max_tokens'] > 0:
                    payload.setdefault('max_tokens',current_config['max_tokens'])
                payload.setdefault('cache_prompt',current_config['cache_prompt'])
                payload.setdefault('chat_template_kwargs', {}).setdefault('enable_thinking',current_config['thinking'])
            if effort is not None:
                reasoning.apply(payload,effort,reasoning.capabilities(current_config,engine.connection(),process),current_config)
            kwargs=payload.get('chat_template_kwargs')
            html_target=None
            if html_version:
                html_target={'version':html_version,'line_count':len(html_edit.source_lines(html_source))}
                if html_repair:
                    html_target['original_request']=html_repair['request']
                    html_target.update(html_edit.diagnostic_context(html_source,html_repair['diagnostics']))
                else:
                    diagnostics=[]
                    try:html_edit.validate(html_source)
                    except html_edit.ValidationError as error:
                        diagnostics.extend({'kind':'syntax',**item} for item in error.diagnostics)
                    diagnostics.extend(chat_history.html_runtime_errors(live_chat,html_version))
                    if diagnostics:
                        html_target.update(html_edit.diagnostic_context(html_source,diagnostics))
            entries={}
            tools=[]
            catalog=None
            read_only=False
            if archive is not None:
                if allow_web:
                    entries['web']=chat_tools.ToolPrompt('web',exa.INSTRUCTION,catalog=exa.TOOLS)
                if allow_image:
                    catalog=image_generation.reference_catalog(archive['chat'],archive['seq'])
                    details=image_generation.reference_instruction(catalog,archive['seq'])
                    entries['image']=chat_tools.ToolPrompt('image',image_generation.INSTRUCTION,details,
                                                           catalog=[image_generation.TOOL])
                if allow_shell:
                    entries['shell']=chat_tools.ToolPrompt('shell',chat_tools.SHELL_INSTRUCTION,
                                                           catalog=chat_tools.SHELL_TOOLS)
                if html_target is not None:
                    original_request=html_repair['request'] if html_repair else chat_history.user_text(live_chat,archive['seq'])
                    read_only=(html_repair is None and html_edit.explicit_read_request(original_request)
                               and not html_edit.explicit_edit_request(original_request))
                    details='Selected HTML version: '+json.dumps(html_target,ensure_ascii=False)
                    entries['pencil']=chat_tools.ToolPrompt('pencil',html_edit.INSTRUCTION,details,
                        temporary=html_edit.READ_INSTRUCTION if read_only else None,catalog=html_edit.TOOLS)
                if entries and not context_memory.Engine(engine.connection()).supports_tools():
                    raise ValueError('The loaded chat template does not support native tool calls.')
                self.tool_mode_pending=live_chat is not None
                self.tool_prompt=chat_tools.selection(live_chat,entries)
                for entry in self.tool_prompt.entries:
                    if entry.mode=='pencil' and read_only:
                        tools.extend((html_edit.SEARCH_TOOL,html_edit.READ_TOOL))
                    elif entry.mode:
                        tools.extend(entry.catalog)
                payload['messages']=context_memory.build(archive['chat'],archive['seq'],current_config,engine.connection(),kwargs,
                    allow_image_reference=allow_image,html_target=html_target,tools=tools,
                    conversation=self.model_conversation(),tool_prompt=self.tool_prompt)
                self.conversation_turn=(archive['seq'],owner,payload['messages'])
            if payload.get('stream'):payload['timings_per_token']=True
            if allow_web or len(entries)>1 or (allow_image and explicit_modes):
                return self.tool_chat(payload,archive,owner,html_source,html_version,html_repair,
                                           original_request if html_target else '',current_config['context'],read_only,
                                           tools=tools,config=current_config,shell_session=session,image_catalog=catalog)
            if html_source is not None:
                return self.tool_chat(payload,archive,owner,html_source,html_version,html_repair,original_request,
                                           current_config['context'],read_only)
            if allow_shell:
                return self.shell_chat(payload,archive,current_config,session)
            if allow_image:
                return self.image_chat(payload,archive,current_config,catalog)
            payload.pop('tools',None)
            payload.pop('tool_choice',None)
            stats=token_stats.TokenStats.for_engine(engine.connection()) if payload.get('stream') else token_stats.TokenStats()
            with self.model_round(payload,300) as response:
                self.send_response(response.status)
                self.send_header('Content-Type', response.headers.get('Content-Type','application/json'))
                self.end_headers()
                headers_sent=True
                saw_done=False
                stream_failed=False
                for line in read_model_stream(response):
                    if line.startswith(b'data:') and line[5:].strip()==b'[DONE]':saw_done=True
                    if payload.get('stream') and line.startswith(b'data:'):
                        try:
                            chunk=json.loads(line[5:].strip())
                            if isinstance(chunk,dict):
                                if any(
                                    choice.get('finish_reason')=='tool_calls' or (choice.get('delta') or {}).get('tool_calls')
                                    for choice in (chunk.get('choices') or [])
                                ):
                                    chunk={'error':{'message':'No tools are authorized for this turn.'}}
                                    line=('data: '+json.dumps(chunk)+'\n\n').encode()
                                stream_failed=bool(chunk.get('error'))
                                metrics=stats.update(chunk)
                                if metrics:chunk['generation_stats']=metrics;line=('data: '+json.dumps(chunk,ensure_ascii=False)+'\n').encode()
                        except (ValueError,TypeError):
                            if line[5:].strip() not in (b'[DONE]',b''):raise ValueError('Invalid model stream data.')
                    line=chat_sync.line(live_chat,line)
                    self.wfile.write(line)
                    self.wfile.flush()
                    if stream_failed:break
                if payload.get('stream') and not saw_done and not stream_failed:
                    chunk={'error':{'message':'Model stream ended before completion.'}}
                    chat_sync.event(live_chat,chunk)
                    self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode());self.wfile.flush()
        except (ValueError,KeyError,TypeError) as e:
            chunk={'error':{'message':str(e)}}
            chat_sync.event(live_chat,chunk)
            if headers_sent:
                try:self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode());self.wfile.flush()
                except OSError:pass
                return
            return self.json_response(400,{'error':{'message':str(e)}})
        except (BrokenPipeError, ConnectionResetError, InterruptedError):
            pass
        except urllib.error.HTTPError as e:
            chat_sync.event(live_chat,{'error':str(e)})
            self.send_response(e.code)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(e.read())
        except (OSError,RuntimeError,http.client.HTTPException) as e:
            chunk={'error':{'message':str(e) if isinstance(e,RuntimeError) else 'Model connection failed.'}}
            chat_sync.event(live_chat,chunk)
            if headers_sent:
                try:self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode());self.wfile.flush()
                except OSError:pass
                return
            self.send_response(503)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'error':{'message':'Model is starting or unavailable.'}}).encode())

        finally:
            if shell_id is not None:shell_tool.unregister(shell_id)
            if live_chat is not None:
                entry=chat_sync.get(live_chat)
                try:
                    if entry:
                        state='error' if entry['failed'] else 'complete' if entry['done'] else 'stopped'
                        chat_history.mutate('finish',{'chat':live_chat,'seq':entry['seq'],'generation_id':owner,
                            'answer':entry['answer'],'thinking':entry['thinking'],'status':state,'generation_stats':entry.get('generation_stats'),
                            'html_failure':getattr(self,'html_failure',None),'html_change':getattr(self,'html_change',None),
                            'tool_context':getattr(self,'tool_context',None)},authoritative=True)
                except (ValueError,OSError) as e:print('Sync finish:',e,flush=True)
                finally:chat_sync.finish(live_chat,owner)

    def tool_chat(self,payload,archive,owner,source,version,repair,original_request,context,read_only=False,
                       *,tools=None,config=None,shell_session=None,image_catalog=None):
        live_chat=self.live_chat
        combined=tools is not None
        if tools is None:
            tools=[html_edit.SEARCH_TOOL,html_edit.READ_TOOL] if read_only else html_edit.TOOLS
        counter=self.context_counter(payload.get('chat_template_kwargs'))
        vision=counter.has_vision() if combined else False
        web_client=exa.Client() if any(t['function']['name'] in exa.NAMES for t in tools) else None
        shell_names={tool['function']['name'] for tool in chat_tools.SHELL_TOOLS} if shell_session else set()
        shell_index=0
        pending_views={}
        pending_images=[]
        image_index=0
        final_answer=''
        base=[dict(message) for message in payload['messages']]
        exchanges=[]
        changes_in_turn=[]
        compacted=False
        round_number=0
        expected_edit=bool(repair) or html_edit.explicit_edit_request(original_request)
        read_succeeded=False
        read_calls=set()
        answer_after_read=False
        recover_read_used=False
        recover_edit_used=False
        required_tool=html_edit.READ_TOOL if html_edit.explicit_read_request(original_request) else None
        current,current_id=source,version
        parent=repair.get('base_version',version) if repair else version
        baseline=source
        if repair and repair.get('base_version'):
            with chat_history.connect() as db:
                try:baseline,_=chat_history.read_html_block(db,live_chat,{'block_id':parent})
                except ValueError:pass # Old repairs can outlive a stored reference.
        failure=repair

        def event_bytes(chunk,*,commit=True):
            chat_sync.event(live_chat,chunk,commit=commit)
            return ('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode()

        def send(chunk):
            if shell_session:shell_session.check()
            self.wfile.write(event_bytes(chunk))
            self.wfile.flush()

        def send_event(**extra):
            send(extra)

        def publish_images():
            for index,prompt in pending_images:
                send({'image_generated':True,'image_index':index,'image_prompt':prompt,'image_status':''})
            pending_images.clear()

        def complete():
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
            chat_sync.event(live_chat,'[DONE]')

        def report_failure(message):
            if source is None:
                send({'error':{'message':message}})
                return
            self.html_failure=failure
            send({'error':{'message':message},'html_edit_error':True,'html_repair_available':failure is not None})

        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        try:
            stats=token_stats.TokenStats.for_engine(engine.connection())
            while True:
                round_number+=1
                round_tools=[required_tool] if required_tool is not None else tools
                if answer_after_read and combined and required_tool is None:
                    round_tools=[tool for tool in tools if tool['function']['name'] not in (html_edit.READ_NAME,html_edit.SEARCH_NAME)]
                round_choice='required' if required_tool is not None else 'none' if answer_after_read and (not combined or not round_tools) else 'auto'
                required_tool=None
                while True:
                    messages=base+context_memory.flatten(exchanges)
                    if compacted and current_id is not None:
                        # The initial request names the original version. Keep
                        # the current ID available if an old result was dropped.
                        latest=dict(base[-1])
                        state='Current HTML version for tools: '+current_id
                        content=latest['content']
                        latest['content']=content+'\n\n'+state if isinstance(content,str) else [*content,{'type':'text','text':state}]
                        messages[len(base)-1]=latest
                    input_tokens=counter.count(messages,round_tools)
                    if input_tokens<=context-64:break
                    if counter.conversation is None and context_memory.drop_oldest_turn(base):
                        continue
                    if len(exchanges)>1:
                        exchanges.pop(0)
                        compacted=True
                    elif combined and self.shrink_visual_result(exchanges):
                        continue
                    else:
                        raise ValueError('The latest tool exchange exceeds the model context. Try a smaller excerpt or edit.')
                limit=payload.get('max_tokens',-1)
                output_limit=min(context-input_tokens,limit) if isinstance(limit,int) and limit>0 else context-input_tokens
                request=dict(payload,messages=messages,tools=round_tools,tool_choice=round_choice,stream=True,
                             max_tokens=output_limit,timings_per_token=True)
                if pending_views:self.finish_shell_views(pending_views,archive,send_event)
                drafts={}
                stats.next_round()
                assistant=self.read_tool_round(request,stats,send,show_text=not expected_edit or bool(changes_in_turn),
                    on_visible=publish_images if pending_images else None,drafts=drafts if shell_session else None)
                publish_images()
                calls=assistant.get('tool_calls',[])
                if not calls:
                    final_answer=assistant['content']
                    if expected_edit and not changes_in_turn:
                        if not read_succeeded and not recover_read_used:
                            required_tool=html_edit.READ_TOOL
                            recover_read_used=True
                            send({'html_edit_status':'Waiting for the model to read the selected HTML…'})
                            continue
                        if not recover_edit_used:
                            required_tool=html_edit.EDIT_TOOL
                            recover_edit_used=True
                            send({'html_edit_status':'Waiting for the model to apply the edit…'})
                            continue
                        if failure is None:
                            report_failure('The model ended without applying the requested HTML edit.')
                            return
                    if failure is not None:
                        report_failure(str(html_edit.ValidationError(failure['diagnostics'])))
                    else:
                        complete()
                    return
                send({}) # Observe a disconnected client even during tool-only rounds.
                exchange=[assistant]
                allowed={tool['function']['name'] for tool in round_tools} if round_choice!='none' else set()
                for call_number,call in enumerate(calls,1):
                    function=call['function']
                    name=function['name']
                    try:
                        args=json.loads(function['arguments'])
                        if name not in allowed:
                            raise ValueError('This tool is unavailable for this request.')
                        if name in exa.NAMES:
                            result=self.run_web_tool(web_client,name,args,context//len(calls),send)
                            exchange.append({'role':'tool','tool_call_id':call['id'],'content':json.dumps(result,ensure_ascii=False)})
                            continue
                        if name in shell_names:
                            shell_index+=1
                            exchange.append(self.execute_shell_call(name,call['id'],args,drafts.get(call['id']),shell_index,
                                shell_session,archive,payload,config,stats,counter,vision,pending_views,send_event))
                            continue
                        if name=='generate_image':
                            index=image_index+1
                            png=self.generate_combined_image(config,archive,args,image_catalog,index,send)
                            image_index=index
                            image_id,reference=image_generation.generated_reference(archive['seq'],index)
                            image_catalog[image_id]=reference
                            pending_images.append((index,args['prompt']))
                            send({'image_pending':index})
                            try:result=image_generation.inspection_content(png) if vision else 'Image generation completed successfully.'
                            except (ValueError,OSError):result='Image generation completed successfully. The preview is unavailable.'
                            marker='\nReference ID: '+image_id
                            if isinstance(result,list):result[0]['text']+=marker
                            else:result+=marker
                            exchange.append({'role':'tool','tool_call_id':call['id'],'content':result})
                            if not vision:publish_images()
                            counter=self.context_counter(payload.get('chat_template_kwargs'))
                            continue
                        if read_only:
                            call_key=(function['name'],json.dumps(args,sort_keys=True))
                            if call_key in read_calls:
                                answer_after_read=True
                                raise ValueError('This lookup already ran. Answer from the previous tool result.')
                            read_calls.add(call_key)
                        if not isinstance(args,dict) or args.get('version')!=current_id:
                            raise ValueError('Use the currently available HTML version: '+current_id)
                        tool_chars=min(8000,max(64,context//max(3,2*len(calls))))
                        if function['name']==html_edit.SEARCH_NAME:
                            result=html_edit.search_lines(current,args,max_chars=min(1600,tool_chars))
                            result.update(status='ok',version=current_id,applied_edit=False)
                            read_succeeded=read_succeeded or bool(result['matches'])
                            send({'code_search':result})
                        elif function['name']==html_edit.READ_NAME:
                            result=html_edit.read_lines(current,args,max_chars=tool_chars)
                            result.update(status='ok',version=current_id,applied_edit=False)
                            read_succeeded=True
                            send({'code_read':{key:result[key] for key in ('version','start_line','start_column','text')}})
                        elif function['name']==html_edit.EDIT_NAME:
                            if read_only:raise ValueError('This request only authorizes reading the HTML.')
                            if set(args)!={'version','edits'}:raise ValueError('Provide version and edits.')
                            changed=html_edit.apply_edits(current,{'edits':args['edits']})
                            changed=changed.replace('\r\n','\n').replace('\r','\n')
                            try:
                                html_edit.validate(changed)
                            except html_edit.ValidationError as error:
                                failure={'source':changed,'diagnostics':error.diagnostics,
                                         'request':original_request,'base_version':parent}
                                current,current_id=changed,f'{version}/draft-{round_number}-{call_number}'
                                result={'status':'invalid','version':current_id,
                                        **html_edit.diagnostic_context(changed,error.diagnostics)}
                            else:
                                chunk={'choices':[{'delta':{'content':html_edit.markdown_block(changed)}}],'html_result':True}
                                event_bytes(chunk,commit=False)
                                new_id=html_edit.block_id(archive['seq'],html_edit.code_revision(owner),
                                                          chunk['timeline'][-1]['start'],0)
                                chunk['html_edit_version']=new_id
                                output=('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode()
                                changes=html_edit.change_details(baseline,changed)
                                self.wfile.write(output)
                                self.wfile.flush()
                                chat_sync.event(live_chat,chunk)
                                change={'previous_version':parent,'current_version':new_id,'changes':changes}
                                self.html_change={**change,'earlier_edits':changes_in_turn.copy()} if changes_in_turn else change
                                changes_in_turn.append(change)
                                result={'status':'applied','version':new_id,**change,
                                        'validation':'passed','already_shown_to_user':True}
                                current,current_id=changed,new_id
                                baseline,parent=changed,new_id
                                failure=None
                        else:
                            raise ValueError('Tool unavailable.')
                    except (ValueError,TypeError) as error:
                        result={'status':'error','message':str(error)}
                        if current_id is not None:result['version']=current_id
                    exchange.append({'role':'tool','tool_call_id':call['id'],'content':json.dumps(result,ensure_ascii=False)})
                exchanges.append(exchange)
        except (BrokenPipeError,ConnectionResetError,InterruptedError):
            if shell_session:shell_session.stop()
        except (OSError,ValueError,RuntimeError,AttributeError,IndexError,KeyError,TypeError,http.client.HTTPException) as error:
            if isinstance(error,urllib.error.HTTPError):
                error.close()
                message='The model rejected the tool request. Check tool support and context length.'
            else:
                message=str(error) if isinstance(error,(ValueError,RuntimeError)) else 'The tool response could not be completed.'
            if changes_in_turn and failure is None:
                send({'choices':[{'delta':{'content':'The HTML passed validation. The model could not finish its reply.'}}]})
                complete()
            else:report_failure(message)
        finally:
            if combined and exchanges:
                self.remember_tool_exchanges(archive,owner,exchanges,final_answer)
            if pending_images:
                try:publish_images()
                except (OSError,InterruptedError):pass
            for step in pending_views:
                chat_history.finish_shell(live_chat,archive['seq'],step,'',None,
                                          'stopped' if shell_session.cancelled.is_set() else 'error')

    def read_tool_round(self,request,stats,send,*,show_text=True,on_visible=None,drafts=None):
        calls={}
        text=[]
        thought=[]
        argument_size=0
        finish=None
        done=False
        with self.model_round(request,300) as response:
            for line in read_model_stream(response):
                if not line.startswith(b'data:'):continue
                raw=line[5:].strip()
                if raw==b'[DONE]':
                    done=True
                    break
                if not raw:continue
                chunk=json.loads(raw)
                if chunk.get('error'):raise RuntimeError('The model could not continue the tool response.')
                metrics=stats.update(chunk)
                if metrics:send({'generation_stats':metrics})
                choices=chunk.get('choices') or []
                if not choices:continue
                choice=choices[0]
                delta=choice.get('delta') or {}
                visible={key:delta[key] for key in ('content','reasoning_content') if isinstance(delta.get(key),str) and delta[key]}
                if visible:
                    if on_visible:
                        on_visible()
                        on_visible=None
                    text.append(visible.get('content',''))
                    thought.append(visible.get('reasoning_content',''))
                    if show_text:
                        send({'choices':[{'delta':visible}]})
                    elif visible.get('reasoning_content'):
                        send({'choices':[{'delta':{'reasoning_content':visible['reasoning_content']}}]})
                for call in delta.get('tool_calls') or []:
                    fn=calls.setdefault(call.get('index',0),{'id':'','name':'','arguments':[]})
                    fn['id']+=call.get('id') or ''
                    part=call.get('function') or {}
                    fn['name']+=part.get('name') or ''
                    args=part.get('arguments') or ''
                    argument_size+=1+len(args)+len(part.get('name') or '')+len(call.get('id') or '')
                    if argument_size>4*html_edit.MAX_HTML_BYTES:
                        raise ValueError('The model sent too many arguments for this HTML edit.')
                    fn['arguments'].append(args)
                    if drafts is not None and fn['name']=='run_shell':
                        preview=shell_tool.command_preview(''.join(fn['arguments']))
                        if preview is not None and preview!=fn.get('preview'):
                            fn['preview']=preview
                            draft=fn.setdefault('draft',uuid.uuid4().hex)
                            send({'shell_event':{'type':'writing','draft_id':draft,'command':preview}})
                finish=choice.get('finish_reason') or finish
        if not done or not finish or (finish=='tool_calls')!=bool(calls):
            raise RuntimeError('The model ended before the tool response was complete.')
        assistant={'role':'assistant','content':''.join(text)}
        if thought:assistant['reasoning_content']=''.join(thought)
        if calls:
            assistant['tool_calls']=[
                {'id':fn['id'] or uuid.uuid4().hex[:12],'type':'function',
                 'function':{'name':fn['name'],'arguments':''.join(fn['arguments'])}}
                for _,fn in sorted(calls.items())
            ]
            if drafts is not None:
                for call,(_,fn) in zip(assistant['tool_calls'],sorted(calls.items())):
                    if 'draft' in fn:drafts[call['id']]=fn['draft']
        return assistant

    def run_web_tool(self,client,name,args,context,send):
        search=name=='web_search_exa'
        description='Web search' if search else 'Read web page'
        subject=args.get('query' if search else 'urls') if isinstance(args,dict) else None
        if isinstance(subject,list):subject=' · '.join(value for value in subject if isinstance(value,str))
        if not isinstance(subject,str):subject=''
        send({'web_status':'Searching the web…' if search else 'Reading web pages…'})
        try:
            text=client.call(name,args,min(4200,max(500,context//2)))
            result={'status':'ok','evidence':text}
        except (ValueError,KeyError,TypeError,http.client.HTTPException) as error:
            text=str(error) if isinstance(error,ValueError) else 'Could not read Exa’s response.'
            result={'status':'error','message':text}
        send({'web_status':'','web_result':{'label':description,'subject':subject[:250],
                                            'text':text,'status':result['status']}})
        return result

    def remember_tool_exchanges(self,archive,owner,exchanges,answer):
        messages=context_memory.flatten(exchanges)
        saved=[]
        for message in messages:
            content=message['content']
            if isinstance(content,list):
                content='\n'.join(part['text'] for part in content if part['type']=='text')
                content+='\n[The image was shown on this earlier tool call.]'
            saved.append({**message,'content':content})
        self.tool_context=json.dumps({'messages':saved,'answer':answer},ensure_ascii=False)
        try:conversation=self.model_conversation()
        except (OSError,ValueError):return
        if conversation is not None:
            conversation.tool_exchanges=(archive['seq'],owner,messages)

    @staticmethod
    def shrink_visual_result(exchanges):
        for exchange in exchanges:
            for message in exchange:
                if message['role']=='tool' and isinstance(message['content'],list):
                    message['content']='The image preview exceeds the remaining model context.'
                    return True
        return False

    def finish_shell_views(self,pending,archive,send_event):
        for step,(message,reference) in list(pending.items()):
            content=message['content']
            success=isinstance(content,list)
            if success:error=''
            else:
                try:error=json.loads(content).get('error','Image preview unavailable.')
                except ValueError:error=content
            state='complete' if success else 'error'
            chat_history.finish_shell(archive['chat'],archive['seq'],step,error,None,state,reference.get('digest') if success else None)
            pending.pop(step)
            if error:send_event(shell_event={'type':'output','idx':step,'text':error})
            send_event(shell_event={'type':'end','idx':step,'status':state,'exit_code':None})

    def generate_combined_image(self,config,archive,args,catalog,index,send):
        global process,image_busy
        if not isinstance(args,dict) or not isinstance(args.get('prompt'),str) or not args['prompt'].strip():
            raise ValueError('Provide a prompt for the image.')
        if not image_generation.available():raise ValueError('Image backend unavailable.')
        references=image_generation.read_references(archive['chat'],args.get('reference_ids',[]),catalog)
        with state_lock:
            if active_requests!=1 or image_busy or voice_capture.session:
                raise ValueError('Wait until other requests finish before generating an image.')
            image_busy=True
        def status(text):
            send({'image_status':text})
        try:
            send({'image_tool_call':True})
            status('Loading image model…')
            stop_engine(process)
            process=None
            try:
                png=image_generation.generate(args,status,references)
                chat_history.store_image(archive['chat'],archive['seq'],png,args['prompt'],index)
            finally:
                try:status('Restoring chat model…')
                except (OSError,InterruptedError):pass
                # Diffusion and the chat model share GPU memory.
                process=engine.start(config,check_updates=False)
            return png
        finally:
            with state_lock:image_busy=False

    def shell_chat(self,payload,archive,current_config,session):
        import uuid
        session.check()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        def send_event(delta=None,**extra):
            session.check()
            chunk={'choices':[{'delta':delta or {}}],**extra}
            chat_sync.event(getattr(self,'live_chat',None),chunk)
            self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode())
            self.wfile.flush()
        messages=[dict(m) for m in payload['messages']]
        counter=self.context_counter(payload.get('chat_template_kwargs'))
        vision=counter.has_vision()
        base=messages[:]
        rounds=[]
        stats=token_stats.TokenStats.for_engine(engine.connection())
        idx=0
        last_boundary=0
        pending_views={}
        chat,seq=archive['chat'],archive['seq']
        tools=chat_tools.SHELL_TOOLS
        budget=current_config['context']-min(512,max(128,current_config['context']//4))
        try:
            while True:
                session.check()
                # Retain the current user message and complete recent tool
                # exchanges; trim older context when it no longer fits.
                while counter.count(base+[m for group in rounds for m in group],tools)>budget:
                    if counter.conversation is None and context_memory.drop_oldest_turn(base):continue
                    elif len(rounds)>1:rounds.pop(0)
                    elif rounds and any(m['role']=='tool' and isinstance(m['content'],list) for m in rounds[-1]):
                        # Do not abort the whole request if a visual result cannot fit.
                        # The model receives an explicit error for the omitted preview.
                        for m in reversed(rounds[-1]):
                            if m['role']=='tool' and isinstance(m['content'],list):
                                m['content']=json.dumps({'status':'error','error':'Image preview does not fit the remaining model context. Increase Context length or inspect fewer images.'})
                                break
                    else:raise ValueError('Shell conversation exceeded model context. Continue in a new message.')
                plan={**payload,'messages':base+[m for group in rounds for m in group],
                      'tools':tools,'tool_choice':'auto','stream':True}
                # Finish visual steps only after deciding what fits the next inference.
                self.finish_shell_views(pending_views,archive,send_event)
                stats.next_round()
                if idx>last_boundary:
                    send_event(shell_round={'after':idx})
                    last_boundary=idx
                calls={}
                finish=None
                saw_done=False
                text=''
                thought=''
                with self.model_round(plan,300) as response:
                    for line in read_model_stream(response):
                        session.check()
                        if not line.startswith(b'data:'):continue
                        raw=line[5:].strip()
                        if raw==b'[DONE]':saw_done=True;break
                        chunk=json.loads(raw)
                        if chunk.get('error'):raise RuntimeError(str(chunk['error']))
                        metrics=stats.update(chunk)
                        if metrics:send_event(generation_stats=metrics)
                        choices=chunk.get('choices') or []
                        if not choices:continue
                        choice=choices[0]
                        delta=choice.get('delta') or {}
                        visible={k:delta[k] for k in ('content','reasoning_content') if delta.get(k)}
                        text+=delta.get('content') or ''
                        thought+=delta.get('reasoning_content') or ''
                        if visible:send_event(visible)
                        for call in delta.get('tool_calls') or []:
                            fn=calls.setdefault(call.get('index',0),{'id':'','name':'','arguments':'','draft_id':uuid.uuid4().hex,'preview':None})
                            if call.get('id'):fn['id']+=call['id']
                            for k,v in (call.get('function') or {}).items():
                                if k in ('name','arguments') and isinstance(v,str):fn[k]+=v
                            if fn['name']=='run_shell':
                                preview=shell_tool.command_preview(fn['arguments'])
                                if preview is not None and preview!=fn['preview']:
                                    fn['preview']=preview
                                    send_event(shell_event={'type':'writing','draft_id':fn['draft_id'],'command':preview})
                        finish=choice.get('finish_reason') or finish
                if not saw_done or not finish:raise RuntimeError('Model stream ended before completion.')
                if not calls:
                    if finish=='tool_calls':raise RuntimeError('Missing shell tool call.')
                    break
                if finish!='tool_calls':raise RuntimeError('Incomplete shell tool call.')
                assistant={'role':'assistant','content':text,'tool_calls':[]}
                if thought:assistant['reasoning_content']=thought
                group=[assistant]
                for key in sorted(calls):
                    fn=calls[key]
                    if fn['name'] not in ('run_shell','view_image','view_all_images','read_gallery_results'):raise ValueError('Unexpected shell tool.')
                    id=fn['id'] or uuid.uuid4().hex[:12]
                    assistant['tool_calls'].append({'id':id,'type':'function','function':{'name':fn['name'],'arguments':fn['arguments']}})
                    session.check()
                    args=json.loads(fn['arguments'])
                    idx+=1
                    group.append(self.execute_shell_call(fn['name'],id,args,fn['draft_id'],idx,session,
                                 archive,payload,current_config,stats,counter,vision,pending_views,send_event))
                rounds.append(group)
            chat_sync.event(getattr(self,'live_chat',None),'[DONE]')
            self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush()
        except (InterruptedError,BrokenPipeError,ConnectionResetError):
            session.stop()
        except Exception as e:
            print('Shell tool:',e,flush=True)
            try:send_event(shell_error=str(e))
            except (OSError,InterruptedError):pass
        finally:
            for step in pending_views:
                chat_history.finish_shell(chat,seq,step,'',None,'stopped' if session.cancelled.is_set() else 'error')

    def execute_shell_call(self,name,id,args,draft_id,idx,session,archive,payload,current_config,
                           stats,counter,vision,pending_views,send_event):
        chat,seq=archive['chat'],archive['seq']
        if name=='read_gallery_results':
            command=json.dumps(args,ensure_ascii=True)
            chat_history.start_shell(chat,seq,idx,command,'',kind='gallery_results')
            state='error';output='';result={'status':'error','error':'Gallery lookup failed.'}
            try:
                send_event(shell_event={'type':'start','idx':idx,'kind':'gallery_results','command':command,'cwd':''})
                result=chat_history.read_gallery_results(chat,args)
                state='complete'
            except (InterruptedError,BrokenPipeError,ConnectionResetError):
                state='stopped';raise
            except (ValueError,OSError) as e:result={'status':'error','error':str(e)}
            finally:
                if state!='stopped':output=json.dumps(result,ensure_ascii=True,indent=2)
                chat_history.finish_shell(chat,seq,idx,output,None,state)
            send_event(shell_event={'type':'output','idx':idx,'text':output})
            send_event(shell_event={'type':'end','idx':idx,'status':state,'exit_code':None})
            return {'role':'tool','tool_call_id':id,'content':json.dumps(result,ensure_ascii=True)}
        if name=='view_all_images':
            path=args.get('path','') if isinstance(args,dict) else ''
            path=path if isinstance(path,str) else ''
            if path and os.path.isabs(path) and '\0' not in path:path=os.path.abspath(path)
            chat_history.start_shell(chat,seq,idx,path,'',kind='view_all_images')
            state='error'
            def notify_gallery(total=None,items=None,notes=None):
                session.check()
                try:
                    if total is not None:
                        chat_history.set_gallery_total(chat,seq,idx,total)
                        send_event(shell_event={'type':'gallery_total','idx':idx,'total':total})
                    if items:
                        chat_history.store_gallery_items(chat,seq,idx,items)
                        public=[{k:v for k,v in item.items() if k!='digest'} for item in items]
                        send_event(shell_event={'type':'gallery_items','idx':idx,'items':public})
                    if notes:
                        notes=notes+'\n\n'
                        chat_history.append_gallery_notes(chat,seq,idx,notes)
                        send_event(shell_event={'type':'output','idx':idx,'text':notes})
                except (BrokenPipeError,ConnectionResetError):
                    session.stop();raise InterruptedError('Gallery stopped.')
            def infer_gallery(messages,limit):
                session.check()
                stats.next_round()
                internal={**payload,'messages':messages,'stream':True,'max_tokens':limit,
                          'chat_template_kwargs':{**(payload.get('chat_template_kwargs') or {}),'enable_thinking':False}}
                internal.pop('tools',None);internal.pop('tool_choice',None)
                # The worker cannot call any tools. Its visible output is
                # tool evidence, not a second assistant speech bubble.
                done=False;finish_reason=None;parts=[]
                with llama_client.endpoint(engine.connection()).open('/v1/chat/completions',internal,timeout=300) as response:
                    for line in read_model_stream(response):
                        session.check()
                        if not line.startswith(b'data:'):continue
                        raw=line[5:].strip()
                        if raw==b'[DONE]':done=True;break
                        chunk=json.loads(raw)
                        if chunk.get('error'):raise RuntimeError(str(chunk['error']))
                        metrics=stats.update(chunk)
                        if metrics:
                            try:send_event(generation_stats=metrics)
                            except (BrokenPipeError,ConnectionResetError):
                                session.stop();raise InterruptedError('Gallery stopped.')
                        for choice in (chunk.get('choices') or [])[:1]:
                            delta=choice.get('delta') or {}
                            if delta.get('tool_calls'):raise RuntimeError('Unexpected tool call from gallery worker.')
                            parts.append(delta.get('content') or '')
                            finish_reason=choice.get('finish_reason') or finish_reason
                if not done or finish_reason!='stop':raise RuntimeError('Visual analysis did not finish; try a smaller batch or larger context.')
                return ''.join(parts).strip()
            try:
                send_event(shell_event={'type':'start','idx':idx,'kind':'view_all_images','command':path,'cwd':''})
                if not vision:raise ValueError('The current chat model does not support vision.')
                context=stats.context_limit or current_config['context']
                goal=chat_history.user_text(chat,seq)
                result=gallery.inspect(session,args,goal,counter,context,infer_gallery,notify_gallery,min(1536,max(128,context//6)))
                state=result['status']
                result['gallery']={'seq':seq,'idx':idx,'directory':path}
                result['lookup']='Use read_gallery_results with this seq and idx to resolve any image numbers to exact absolute paths; query in pages of up to 10.'
                if state=='complete' and not result['total']:
                    notify_gallery(notes=result['observations'])
            except (InterruptedError,BrokenPipeError,ConnectionResetError):
                state='stopped';session.stop();raise InterruptedError('Gallery stopped.')
            except Exception as e:
                result={'status':'error','error':str(e),'note':'Gallery inspection stopped before completion. Use the displayed counts; do not claim all images were analyzed.'}
                notify_gallery(notes=str(e))
            finally:
                chat_history.finish_gallery(chat,seq,idx,state)
            send_event(shell_event={'type':'end','idx':idx,'status':state,'exit_code':None})
            return {'role':'tool','tool_call_id':id,'content':json.dumps(result,ensure_ascii=True)}
        if name=='view_image':
            path=args.get('path','') if isinstance(args,dict) else ''
            path=path if isinstance(path,str) else ''
            chat_history.start_shell(chat,seq,idx,path,'',kind='view_image')
            reference={}
            message={'role':'tool','tool_call_id':id,'content':''}
            pending_views[idx]=(message,reference)
            send_event(shell_event={'type':'start','idx':idx,'kind':'view_image','command':path,'cwd':''})
            if not vision:
                content=json.dumps({'status':'error','error':'The current chat model does not support vision.'})
            else:
                content=shell_tool.view_image(session,args,reference=reference)
            message['content']=content
            return message
        command,cwd=shell_tool.arguments(args)
        chat_history.start_shell(chat,seq,idx,command,cwd)
        try:
            send_event(shell_event={'type':'start','idx':idx,'draft_id':draft_id,'command':command,'cwd':cwd})
        except (InterruptedError,BrokenPipeError,ConnectionResetError):
            chat_history.finish_shell(chat,seq,idx,'',None,'stopped')
            raise
        result=shell_tool.execute(session,command,cwd,
            lambda text:send_event(shell_event={'type':'output','idx':idx,'text':text}) if text else send_event(),
            lambda output,code,state:chat_history.finish_shell(chat,seq,idx,output,code,state))
        send_event(shell_event={'type':'end','idx':idx,'status':result['status'],'exit_code':result['exit_code']})
        out=result['output']
        if len(out)>4000:out=out[:1000]+'\n[Middle omitted from model context]\n'+out[-3000:]
        return {'role':'tool','tool_call_id':id,'content':json.dumps({**result,'output':out},ensure_ascii=False)}

    def image_chat(self,payload,archive,current_config,catalog=None):
        global process,image_busy
        with state_lock:
            if active_requests!=1 or image_busy or voice_capture.session:
                chat_sync.event(getattr(self,'live_chat',None),{'error':'Wait until other requests finish.'})
                return self.json_response(409,{'error':{'message':'Wait until other requests finish.'}})
            image_busy=True
        headers_sent=False
        def send_event(delta=None,**extras):
            chunk={'choices':[{'delta':delta or {}}],**extras}
            chat_sync.event(getattr(self,'live_chat',None),chunk)
            self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode())
            self.wfile.flush()
        def status(text):
            send_event(image_status=text)
        try:
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            headers_sent=True
            plan=dict(payload)
            messages=[dict(x) for x in payload['messages']]
            if catalog is None:catalog=image_generation.reference_catalog(archive['chat'],archive['seq'])
            plan.update(messages=messages,tools=[image_generation.TOOL],tool_choice='auto',stream=True)
            # The normal chat completion decides whether to call the tool.
            # Preserve the user's thinking and sampling settings; relay text
            # and reasoning as they arrive, and collect native tool deltas.
            calls={}
            finish=None
            saw_done=False
            visible_text=''
            thought=''
            stats=token_stats.TokenStats.for_engine(engine.connection())
            with self.model_round(plan,300) as response:
                for line in read_model_stream(response):
                    if not line.startswith(b'data:'):continue
                    raw=line[5:].strip()
                    if raw==b'[DONE]':saw_done=True;break
                    chunk=json.loads(raw)
                    if chunk.get('error'):raise RuntimeError(str(chunk['error']))
                    metrics=stats.update(chunk)
                    if metrics:send_event(generation_stats=metrics)
                    choices=chunk.get('choices') or []
                    if not choices:continue
                    choice=choices[0]
                    delta=choice.get('delta') or {}
                    visible={k:delta[k] for k in ('content','reasoning_content') if delta.get(k)}
                    visible_text+=delta.get('content') or ''
                    thought+=delta.get('reasoning_content') or ''
                    if visible:send_event(visible)
                    for call in delta.get('tool_calls') or []:
                        index=call.get('index',0)
                        fn=calls.setdefault(index,{'id':'','name':'','arguments':''})
                        fn['id']+=call.get('id') or ''
                        for key,value in (call.get('function') or {}).items():
                            if key in fn and isinstance(value,str):fn[key]+=value
                    finish=choice.get('finish_reason') or finish
            if not saw_done or not finish:raise RuntimeError('Model stream ended before completion.')
            if finish=='tool_calls' and not calls:raise RuntimeError('Missing image tool call.')
            if calls and finish=='tool_calls':
                if any(call['name']!='generate_image' for call in calls.values()):
                    raise ValueError('This turn only permits the image generation tool.')
                if not image_generation.available():raise RuntimeError('Image backend unavailable.')
                fn=calls[min(calls)]
                args=json.loads(fn['arguments'])
                references=image_generation.read_references(archive['chat'],args.get('reference_ids',[]),catalog)
                counter=context_memory.Engine(engine.connection(),payload.get('chat_template_kwargs'))
                inspect=counter.has_vision()
                send_event(image_tool_call=True)
                status('Loading image model…')
                stop_engine(process)
                process=None
                png=None
                stored=False
                def publish():
                    nonlocal stored
                    if stored:return
                    chat_history.store_image(archive['chat'],archive['seq'],png,args['prompt'])
                    stored=True
                    send_event(image_generated=True,image_prompt=args['prompt'])
                try:
                    try:
                        png=image_generation.generate(args,status,references)
                        if not inspect:publish()
                    finally:
                        # Restore the chat model on success, error and cancellation.
                        try:status('Restoring chat model…')
                        except (BrokenPipeError,ConnectionResetError):pass
                        process=engine.start(current_config,check_updates=False)
                    if inspect:
                        status('Inspecting generated image…')
                        try:
                            counter=self.context_counter(payload.get('chat_template_kwargs'))
                            assistant={'role':'assistant','content':visible_text,'tool_calls':[{
                                'id':fn['id'] or uuid.uuid4().hex[:12],'type':'function','function':{
                                    'name':fn['name'],'arguments':fn['arguments']}}]}
                            if thought:assistant['reasoning_content']=thought
                            self.inspect_generated_image(payload,messages,assistant,png,current_config['context'],counter,stats,send_event,publish)
                        except (BrokenPipeError,ConnectionResetError):
                            raise
                        except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,http.client.HTTPException) as error:
                            if isinstance(error,urllib.error.HTTPError):error.close()
                            print('Image inspection:',type(error).__name__,flush=True)
                            publish()
                            send_event({'content':'The model could not finish inspecting the generated image.'})
                finally:
                    if png is not None and not stored:publish()
            elif calls:
                raise RuntimeError('The model did not complete its image tool call.')
            elif context_memory.IMAGE_MARKER.search(visible_text):
                raise RuntimeError('The model described an image without calling the image tool. No image was generated. Please retry.')
            chat_sync.event(getattr(self,'live_chat',None),'[DONE]')
            self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError):
            pass
        except Exception as e:
            print('Image tool:',e,flush=True)
            if headers_sent:
                try:send_event(image_error=str(e))
                except OSError:pass
            else:self.json_response(500,{'error':{'message':str(e)}})
        finally:
            with state_lock:image_busy=False

    def inspect_generated_image(self,payload,messages,assistant,png,context,counter,stats,send_event,publish):
        tool=image_generation.TOOL
        result={'role':'tool','tool_call_id':assistant['tool_calls'][0]['id'],
                'content':image_generation.inspection_content(png)}
        base=messages[:]
        completion=[assistant,result]
        while counter.count(base+completion,[tool])>context-128:
            # Drop an entire older turn, keeping the system instructions and
            # the user's current request alongside the new visual result.
            if not context_memory.drop_oldest_turn(base):break
        limit=payload.get('max_tokens',-1)
        limit=min(limit,512) if isinstance(limit,int) and limit>0 else 512
        data=dict(payload,messages=base+completion,tools=[tool],tool_choice='none',
                  stream=True,max_tokens=limit,timings_per_token=True)
        stats.next_round()
        finish=None
        with self.model_round(data,90) as response:
            for line in read_model_stream(response):
                if not line.startswith(b'data:'):continue
                raw=line[5:].strip()
                if raw==b'[DONE]':
                    if finish in ('stop','length'):return
                    break
                if not raw:continue
                chunk=json.loads(raw)
                if chunk.get('error'):break
                metrics=stats.update(chunk)
                if metrics:send_event(generation_stats=metrics)
                choices=chunk.get('choices') or []
                if not choices:continue
                choice=choices[0]
                delta=choice.get('delta') or {}
                if delta.get('tool_calls'):break
                visible={key:delta[key] for key in ('content','reasoning_content') if delta.get(key)}
                if visible:
                    publish()
                    send_event(visible)
                finish=choice.get('finish_reason') or finish
        raise RuntimeError('The model did not finish inspecting the image.')

    def do_GET(self):
        if not self.request_allowed():return
        path=urlparse(self.path)
        if path.path=='/api/models/catalog':
            snapshot=config
            result=model_selection(snapshot)
            try:models=model_catalog.scan(snapshot.get('models_directory',''))
            except (ValueError,OSError) as error:
                return self.json_response(200,{**result,'models':[],'error':str(error)})
            return self.json_response(200,{**result,'models':[{'id':model.id,'name':model.name} for model in models]})
        if path.path=='/api/mobile/status':
            if not self.is_desktop():return self.json_response(403,{'error':'Desktop authorization required.'})
            return self.json_response(200,mobile_access.status())
        if path.path=='/api/mobile/heartbeat':
            if self.is_desktop():return self.json_response(403,{'error':'Mobile connection required.'})
            if not mobile_access.heartbeat(self.headers.get('Cookie'),self.client_address[0]):
                return self.json_response(403,{'error':'Access revoked or expired.'})
            return self.json_response(200,{'status':'connected'})
        if path.path.startswith('/api/chats'):
            try:
                q=parse_qs(path.query)
                if path.path=='/api/chats':
                    return self.json_response(200,chat_history.list_chats(int(q.get('offset',['0'])[0])))
                if path.path=='/api/chats/sync':
                    return self.json_response(200,chat_history.sync_state(chat_history.ident(q['chat'][0])))
                if path.path=='/api/chats/page':
                    return self.json_response(200,chat_history.page(q['chat'][0],int(q.get('before',['1000000001'])[0])))
                if path.path=='/api/chats/content':
                    return self.json_response(200,{'content':chat_history.content(q['chat'][0],int(q['seq'][0]))})
                if path.path=='/api/chats/generated-image':
                    raw=chat_history.generated_image(q['chat'][0],int(q['seq'][0]),int(q.get('index',['1'])[0]))
                    if raw is None:return self.json_response(404,{'error':'Image not found'})
                    self.send_response(200);self.send_header('Content-Type','image/png');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
                if path.path=='/api/chats/viewed-image':
                    # Only recorded successful views, never an arbitrary client-supplied path.
                    chat,seq,idx=q['chat'][0],int(q['seq'][0]),int(q['idx'][0])
                    position=q.get('position',[None])[0]
                    reference=(chat_history.gallery_image_reference(chat,seq,idx,int(position)) if position is not None
                               else chat_history.viewed_image_reference(chat,seq,idx))
                    if not reference:return self.json_response(404,{'error':'Image reference not found'})
                    with preview_slots:
                        result=shell_tool.view_image(shell_tool.Session(),{'path':reference[0]},expected_digest=reference[1],max_side=256 if q.get('thumb')==['1'] else 1024)
                    if not isinstance(result,list):return self.json_response(404,{'error':'Original image unavailable or changed'})
                    import base64
                    raw=base64.b64decode(result[1]['image_url']['url'].split(',',1)[1],validate=True)
                    self.send_response(200);self.send_header('Content-Type','image/png');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
                if path.path=='/api/chats/media':
                    value=chat_history.content(q['chat'][0],int(q['seq'][0]))
                    import base64
                    items=[p for p in value if isinstance(p,dict) and p.get('type')!='text']
                    item=items[int(q['index'][0])]
                    if item['type']=='image_url':
                        header,data=item['image_url']['url'].split(',',1)
                        mime=header.split(';')[0].removeprefix('data:')
                        if mime not in ('image/png','image/jpeg','image/webp','image/gif'): raise ValueError('Unsupported media')
                    else:
                        data=item['input_audio']['data']; mime='application/octet-stream'
                    raw=base64.b64decode(data,validate=True)
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
                return self.json_response(404,{'error':'Not found'})
            except (ValueError,KeyError,IndexError,TypeError,OSError) as e:
                return self.json_response(400,{'error':str(e)})
        if self.path == '/api/image/settings':
            try:
                c=image_settings.load()
                return self.json_response(200,{'config':c,'defaults':image_settings.DEFAULTS,'runtime':list(c),'loading':loading or image_busy})
            except (ValueError,OSError) as e:return self.json_response(400,{'error':str(e)})
        if self.path == '/api/image/status':
            return self.json_response(200,{'available':image_generation.available()})
        if self.path == '/api/voice/status':
            return self.json_response(200,{'available':self.is_desktop() and voice_capture.available()})
        if self.path == '/api/settings':
            with state_lock: return self.json_response(200,settings_info())
        if self.path == '/api/reasoning':
            with state_lock:
                result=reasoning.capabilities(engine.reasoning_config(config),engine.connection(),None if loading or image_busy or sleeping else process,refresh=True)
                result['revision']=reasoning.revision(config)
                result['model_selection']=model_selection(config)
                if settings.advanced_enabled(config):result['model']+='\nadvanced'
            return self.json_response(200,result)
        if self.path == '/api/health':
            with state_lock:
                if active_requests or image_busy or shell_tool.sessions or voice_capture.session:
                    return self.json_response(503, {'status':'busy'})
                if loading:
                    return self.json_response(503, {'status':'loading'})
                if sleeping:
                    missing=settings.missing_paths(config)
                    return self.json_response(200, {'status':'sleeping','configured':settings.configured(config) and not missing,'missing_model_files':missing})
            try:
                with llama_client.endpoint(engine.connection()).open('/health',timeout=2) as r:
                    self.send_response(r.status)
                    self.send_header('Content-Type','application/json')
                    self.end_headers()
                    self.wfile.write(r.read())
            except OSError:
                self.send_response(503)
                self.end_headers()
            return
        if self.path == '/__instance' and self.is_desktop():
            body=hashlib.sha256((str(ROOT.parent)+':'+str(os.getuid())).encode()).hexdigest().encode()
            self.send_response(200)
            self.send_header('Content-Type','text/plain')
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == '/__version':
            digest = hashlib.sha256()
            for path in sorted(ROOT.rglob('*')):
                if path.is_file():
                    try:
                        digest.update(str(path.relative_to(ROOT)).encode())
                        digest.update(path.read_bytes())
                    except FileNotFoundError:
                        continue
            data = digest.hexdigest().encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            super().do_GET()

    def log_message(self, format, *args):
        pass

if __name__ == '__main__':
    engine_updates.recover()
    chat_history.init()
    model_catalog.preload(config.get('models_directory',''))
    def terminate(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, terminate)
    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        print(f'Quantru: http://{HOST}:{PORT}/', flush=True)
        lan_server=None
        server.lan_available=False
        addr=mobile_access.discover()
        if addr:
            try:
                lan_server=ThreadingHTTPServer((addr,PORT),Handler)
                server.lan_available=True
                threading.Thread(target=lan_server.serve_forever,daemon=True).start()
                print(f'LAN pairing available: http://{addr}:{PORT}/',flush=True)
            except OSError as e:print('LAN listener unavailable:',e,flush=True)
        print('Chat model on standby; loads on first message.', flush=True)
        threading.Thread(target=voice_capture.cleanup_loop,daemon=True).start()
        threading.Thread(target=idle_loop,daemon=True).start()
        def updates_idle():
            return not (loading or active_requests or image_busy or voice_capture.session or shell_tool.sessions)
        def image_updates_enabled():
            try:return image_settings.load()['auto_update']
            except (ValueError,OSError):return False
        threading.Thread(target=engine_updates.loop,args=('image',state_lock,updates_idle,image_updates_enabled),daemon=True).start()
        threading.Thread(target=engine_updates.loop,args=('audio',state_lock,updates_idle,lambda:True),daemon=True).start()
        try:
            server.serve_forever()
        finally:
            if lan_server is not None:
                lan_server.shutdown()
                lan_server.server_close()
            shell_tool.stop_all()
            image_generation.stop()
            with voice_capture.lock: voice_capture.close()
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
