"""
API des reglages : le profil de la chaine, la recherche de la chaine sur YouTube, la
connexion a ytwatch, l'analyse de la chaine par Claude, la description par defaut des
videos, le moteur de transcription et le serveur RadioManager.
"""
import os

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ...core import access, agent, autostart, claude, codex, jobs, power, radiomanager, system, update, youtube_api
from . import pronunciation, service, speech, voices

router = APIRouter()


@router.get("/channel")
def get_channel():
    return service.channel()


@router.put("/channel")
def put_channel(values: dict):
    return service.save_channel(values)


@router.get("/channels/search")
def search_channels(q: str):
    if len(q.strip()) < 2:
        return []
    try:
        return service.search_channels(q)
    except Exception as e:  # noqa: BLE001  yt-dlp leve des erreurs de toutes sortes (reseau, YouTube)
        raise HTTPException(502, f"recherche YouTube impossible : {e}") from e


@router.get("/pronunciations")
def get_pronunciations():
    return pronunciation.entries()


@router.put("/pronunciations")
def put_pronunciations(values: list[dict]):
    try:
        return pronunciation.save(values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class PronunciationTry(BaseModel):
    text: str
    entries: list[dict]


@router.post("/pronunciations/try")
def try_pronunciations(body: PronunciationTry):
    """Ce que la voix recevrait pour une phrase, avec le lexique en cours de saisie (pas encore enregistré)."""
    try:
        return pronunciation.speak(body.text[:2000], pronunciation.clean(body.entries))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class PronunciationScan(BaseModel):
    text: str


@router.get("/pronunciations/scan")
def get_pronunciation_scan():
    return pronunciation.scan_view()


@router.post("/pronunciations/scan")
def start_pronunciation_scan(body: PronunciationScan):
    """L'assistant repère dans un texte les mots que la voix risque de mal dire."""
    try:
        return pronunciation.start_scan(body.text)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class Speech(BaseModel):
    text: str
    voice: str | None = None
    # le lexique en cours de saisie, pour écouter une prononciation avant de l'enregistrer
    entries: list[dict] | None = None


@router.get("/speech")
def get_speech():
    return speech.status()


@router.post("/speech")
def start_speech(body: Speech):
    """Fait dire un texte par une voix du studio : l'écoute arrive par le job rendu."""
    try:
        return speech.start(body.text, body.voice, body.entries)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/speech/{job_id}")
def get_speech_job(job_id: str):
    found = speech.view(jobs.get(job_id))
    if not found:
        raise HTTPException(404, "écoute inconnue")
    return found


@router.get("/speech/{job_id}/audio")
def speech_audio(job_id: str):
    try:
        path = speech.audio_file(job_id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    if not path.is_file():
        raise HTTPException(404, "écoute inconnue")
    return FileResponse(path, media_type="audio/wav")


class DefaultVoice(BaseModel):
    id: str


@router.put("/voices/default")
def put_default_voice(body: DefaultVoice):
    try:
        voices.set_default(body.id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return speech.status()


@router.get("/voices")
def get_voices():
    return voices.voices()


@router.post("/voices/import")
async def import_voices(files: list[UploadFile] = File(...)):
    """Des archives exportées, ou la prise et la fiche d'une voix (les deux fichiers ensemble)."""
    try:
        result = voices.import_files([(f.filename or "", await f.read()) for f in files])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {**result, "voices": voices.voices()}


@router.get("/voices/tuning")
def get_voice_tuning():
    """Les préréglages et les valeurs proposées pour régler une voix."""
    return voices.presets()


@router.put("/voices/{voice_id}/tuning")
def put_voice_tuning(voice_id: str, values: dict):
    """Les réglages de génération d'une voix : {"preset"} ou {"temperature", "steps"}."""
    try:
        voices.set_tuning(voice_id, values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return voices.voices()


@router.get("/voices/{voice_id}/export")
def export_voice(voice_id: str):
    try:
        name, content = voices.export(voice_id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return Response(content, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/voices/{voice_id}/audio")
def voice_audio(voice_id: str):
    try:
        return FileResponse(voices.audio(voice_id), media_type="audio/wav")
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/voices/{voice_id}")
def delete_voice(voice_id: str):
    try:
        voices.remove(voice_id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return voices.voices()


@router.get("/publish")
def get_publish():
    return service.publish_settings()


@router.put("/publish")
def put_publish(values: dict):
    return service.save_publish_settings(values)


@router.get("/motion")
def get_motion():
    """Les profils de mouvement des shorts : leurs valeurs réglées et celles d'usine."""
    from ..animations import motion_presets

    return motion_presets.settings()


@router.put("/motion/{key}")
def put_motion(key: str, values: dict):
    from ..animations import motion_presets

    try:
        return motion_presets.save(key, values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/web")
def get_web():
    return service.web_settings()


@router.put("/web")
def put_web(values: dict):
    try:
        return service.save_web_settings(values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class Ytwatch(BaseModel):
    url: str = ""
    token: str = ""


@router.get("/ytwatch")
def get_ytwatch():
    return service.ytwatch_view()


@router.put("/ytwatch")
def put_ytwatch(body: Ytwatch):
    try:
        return service.save_ytwatch(body.url, body.token)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/ytwatch")
def delete_ytwatch():
    return service.remove_ytwatch()


@router.get("/storage")
def get_storage():
    """La place de chaque projet et ce qui n'y sert plus (projects/cleanup.py)."""
    from ..projects import cleanup

    return cleanup.overview()


@router.post("/storage/purge")
def purge_storage():
    from ..projects import cleanup

    freed = cleanup.purge_all()
    return {"freed": freed, **cleanup.overview()}


class Radiomanager(BaseModel):
    url: str = ""
    token: str = ""


@router.get("/radiomanager")
def get_radiomanager():
    return radiomanager.view()


@router.put("/radiomanager")
def put_radiomanager(body: Radiomanager):
    try:
        return radiomanager.save(body.url, body.token)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/radiomanager")
def delete_radiomanager():
    return radiomanager.remove()


@router.get("/radiomanager/me")
def get_radiomanager_me():
    """Le test de connexion : ce que le serveur dit de cette installation."""
    try:
        return radiomanager.me()
    except ValueError as e:
        raise HTTPException(502, str(e)) from e


class Orders(BaseModel):
    enabled: bool = False
    series: str | None = None
    # le nom de cette machine pour la rédaction ; absent : inchangé
    name: str | None = None


@router.get("/radiomanager/orders")
def get_radiomanager_orders():
    """Les commandes de shorts du serveur : la réception, la série qui les fabrique, les dernières traitées."""
    from ..series import orders

    return orders.view()


@router.put("/radiomanager/orders")
def put_radiomanager_orders(body: Orders):
    from ..series import orders

    try:
        return orders.save(body.enabled, body.series, body.name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/radiomanager/orders/check")
def check_radiomanager_orders():
    """Relit la file tout de suite, sans attendre le prochain tour."""
    from ..series import orders

    try:
        taken = orders.check()
    except ValueError as e:
        raise HTTPException(502, str(e)) from e
    # `taken` : le sujet de la commande prise, ou None si la file n'avait rien pour ce studio
    return {**orders.view(), "taken": taken.get("subject") or "" if taken else None}


@router.get("/claude")
def get_claude():
    return service.claude_models()


@router.put("/claude")
def put_claude(values: dict):
    try:
        return service.save_claude_models(values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# --- Qui encode les rendus : la carte graphique (ou la puce du Mac) ou le processeur ----------

def _encoder() -> dict:
    return {"choice": system.encoder_choice(), "forced": os.environ.get("STUDIO_ENCODER") == "x264",
            **system.hardware_encoder()}


@router.get("/encoder")
def get_encoder():
    return _encoder()


@router.put("/encoder")
def put_encoder(values: dict):
    try:
        system.save_encoder_choice(values.get("choice", ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return _encoder()


# --- Le programme lui-même : sa version, sa mise à jour, son arrêt (voir core/update.py) ----

def _app(force: bool = False) -> dict:
    return {**update.known(force), "running": jobs.running(), "autostart": autostart.state()}


@router.get("/app")
def get_app(check: bool = False):
    """La version installée et ce qui l'attend en ligne ; `check` interroge le dépôt distant tout de suite."""
    return _app(check)


@router.post("/app/update")
def update_app(request: Request):
    """Lance la mise à jour : le studio s'arrête, se met à jour et se relance."""
    access.local_only(request, "la mise à jour du studio")
    found = update.known(True)
    if not found["managed"]:
        raise HTTPException(400, "le studio n'a pas été lancé par son lanceur : mettez-le à jour à la main")
    if not found["ready"]:
        raise HTTPException(400, "aucune mise à jour à faire" if not found["behind"]
                            else "des fichiers du programme ont été modifiés sur ce poste")
    update.start_from_app()
    return {"started": True}


@router.post("/app/autostart")
def set_autostart(values: dict, request: Request):
    """(Windows) Lance ou non le studio au démarrage de l'ordinateur, en service (voir core/autostart.py)."""
    access.local_only(request, "le lancement au démarrage")
    try:
        autostart.enable() if values.get("enabled") else autostart.disable()
    except autostart.Failed as e:
        raise HTTPException(400, str(e)) from e
    return autostart.state()


@router.get("/power")
def get_power():
    """La veille de l'ordinateur pendant que le studio attend des commandes (voir core/power.py)."""
    return power.view()


@router.put("/power")
def put_power(values: dict):
    try:
        return power.save(values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/app/quit")
def quit_app(request: Request):
    """Arrête le studio (l'API, le worker et ce qu'ils ont lancé)."""
    access.local_only(request, "l'arrêt du studio")
    if not update.quit_soon():
        raise HTTPException(400, "le studio n'a pas été lancé par son lanceur : arrêtez-le depuis son terminal")
    return {"stopping": True}


# --- L'assistant du studio : Claude ou ChatGPT (Codex), et les modèles de Codex ----------

def _assistant() -> dict:
    return {**agent.settings(), "codexModels": codex.models()}


@router.get("/assistant")
def get_assistant():
    return _assistant()


@router.put("/assistant")
def put_assistant(values: dict):
    try:
        agent.save(values)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return _assistant()


# --- Compte Claude : connexion et déconnexion ----------------------------------------
# Réservé à ce Mac : le studio écoute aussi sur le réseau local (prompteur), et personne d'autre
# ne doit pouvoir y brancher son propre compte ni déconnecter celui de l'auteur.

def _local(request: Request) -> None:
    access.local_only(request, "la gestion du compte Claude")


def _claude_account() -> dict:
    return {**claude.auth_status(), **claude.login_state()}


@router.get("/claude/account")
def get_claude_account(request: Request):
    _local(request)
    return _claude_account()


@router.post("/claude/login")
def claude_login(request: Request):
    _local(request)
    try:
        claude.login_start()
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return _claude_account()


class ClaudeCode(BaseModel):
    code: str


@router.post("/claude/code")
def claude_code(request: Request, body: ClaudeCode):
    _local(request)
    try:
        claude.login_code(body.code)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    return _claude_account()


@router.post("/claude/cancel")
def claude_cancel(request: Request):
    _local(request)
    claude.login_cancel()
    return _claude_account()


@router.delete("/claude/account")
def claude_logout(request: Request):
    _local(request)
    try:
        claude.logout()
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return _claude_account()


# --- Compte ChatGPT (Codex) : il génère les miniatures par l'abonnement -----------------

@router.get("/chatgpt/account")
def get_chatgpt_account(request: Request):
    _local(request)
    return codex.account()


@router.post("/chatgpt/login")
def chatgpt_login(request: Request):
    _local(request)
    try:
        codex.login_start()
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return codex.account()


@router.post("/chatgpt/cancel")
def chatgpt_cancel(request: Request):
    _local(request)
    codex.login_cancel()
    return codex.account()


@router.delete("/chatgpt/account")
def chatgpt_logout(request: Request):
    _local(request)
    try:
        codex.logout()
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return codex.account()


class Transcription(BaseModel):
    engine: str
    key: str = ""


@router.get("/transcription")
def get_transcription():
    return service.transcription_view()


@router.put("/transcription")
def put_transcription(body: Transcription):
    try:
        return service.save_transcription(body.engine, body.key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/transcription/keys/{engine}")
def delete_transcription_key(engine: str):
    return service.remove_transcription_key(engine)


@router.get("/analysis")
def get_analysis():
    return service.analysis_view()


@router.post("/analysis")
def start_analysis():
    try:
        return service.start_analysis()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/analysis/cancel")
def cancel_analysis():
    return service.cancel_analysis()


# --- Compte YouTube (publication) ------------------------------------------------------

@router.get("/youtube")
def get_youtube():
    return service.youtube_view()


@router.post("/youtube/client")
def upload_youtube_client(file: UploadFile = File(...)):
    """Le client OAuth (client_secret.json) : le remplacer déconnecte le compte."""
    try:
        youtube_api.save_client(file.file.read())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return service.youtube_view()


@router.post("/youtube/connect")
def connect_youtube():
    try:
        return service.start_youtube_connect()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/youtube/cancel")
def cancel_youtube():
    return service.cancel_youtube_connect()


@router.delete("/youtube")
def disconnect_youtube():
    youtube_api.disconnect()
    return service.youtube_view()
