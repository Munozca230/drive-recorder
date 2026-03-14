"""
Grabador automatico de clases de Google Drive.
Usa MediaRecorder + captureStream() para capturar video y audio
directamente del reproductor de Drive mientras reproduce a 2x.

Uso:
  1. Edita links.txt con los links de Google Drive
  2. python grabar.py
  3. La primera vez se abrira un navegador para que inicies sesion en Google.
     Despues de eso, la sesion queda guardada.
  4. python grabar.py --test  (solo graba 1 clase para probar)
"""

import asyncio
import base64
import re
import sys
import os
import shutil
from pathlib import Path
from datetime import datetime

# ── Configuracion ──────────────────────────────────────────────
VELOCIDAD = 2.0           # Velocidad de reproduccion
CARPETA_SALIDA = "grabaciones"
ARCHIVO_LINKS = "links.txt"
PERFIL_NAVEGADOR = "chrome_profile"
MAX_PARALELO = 6
TIMEOUT_VIDEO_MS = 3 * 60 * 60 * 1000  # 3 horas max por video (en ms)
TEST_DURACION_SEG = 60                  # Segundos a grabar en modo --test
CHUNK_SIZE = 2 * 1024 * 1024            # 2MB para transferencia de blob
# ───────────────────────────────────────────────────────────────


def leer_links(archivo: str) -> list[dict]:
    entries = []
    path = Path(archivo)
    if not path.exists():
        print(f"Error: No se encontro {archivo}")
        sys.exit(1)

    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("|", 1)
        url = parts[0].strip()
        nombre = parts[1].strip() if len(parts) > 1 else f"clase_{i}"
        if "drive.google.com" not in url:
            print(f"  Saltando linea {i}: no es un link de Drive: {url}")
            continue
        nombre = re.sub(r'[<>:"/\\|?*]', '_', nombre)
        entries.append({"url": url, "nombre": nombre})

    return entries


async def login_google(perfil_dir: str):
    from playwright.async_api import async_playwright

    print("\n=== INICIO DE SESION ===")
    print("Se abrira un navegador. Inicia sesion en tu cuenta de Google.")
    print("Cuando termines, presiona Enter aqui.\n")

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            perfil_dir,
            headless=False,
            viewport={"width": 1280, "height": 720},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://accounts.google.com")
        try:
            await asyncio.get_event_loop().run_in_executor(
                None, lambda: input("Presiona Enter cuando hayas iniciado sesion...")
            )
        except EOFError:
            pass
        await context.close()

    print("Sesion guardada.\n")


async def _encontrar_frame_con_video(page):
    """Busca el <video> en todos los frames usando la API de Playwright."""
    video = await page.query_selector("video")
    if video:
        return page, video
    for frame in page.frames:
        try:
            video = await frame.query_selector("video")
            if video:
                return frame, video
        except Exception:
            continue
    return None, None


async def _iniciar_video(page, nombre: str):
    """Encuentra el video, lo reproduce y configura velocidad. Retorna (frame, exito)."""
    speed = VELOCIDAD
    frame, video = None, None

    for intento in range(5):
        frame, video = await _encontrar_frame_con_video(page)
        if video:
            break
        if intento == 0:
            print(f"  [{nombre}] Buscando video...")
        try:
            await page.mouse.click(640, 360)
        except Exception:
            pass
        await page.wait_for_timeout(3000)

    if not video:
        return None, False

    # Click real de Playwright para iniciar reproduccion (trusted gesture)
    try:
        await video.click(timeout=5000)
    except Exception:
        await page.mouse.click(640, 360)

    await page.wait_for_timeout(2000)

    # Configurar velocidad
    await frame.evaluate(f"""
        () => {{
            const v = document.querySelector('video');
            if (!v) return;
            v.playbackRate = {speed};
            v.muted = false;
            // Mantener velocidad (Drive a veces la resetea)
            setInterval(() => {{
                if (v.playbackRate !== {speed}) v.playbackRate = {speed};
            }}, 1000);
        }}
    """)

    # Verificar que esta reproduciendo
    await page.wait_for_timeout(2000)
    state = await frame.evaluate("""
        () => {
            const v = document.querySelector('video');
            if (!v) return {paused: true, duration: 0};
            return {paused: v.paused, duration: v.duration || 0};
        }
    """)

    if state["paused"]:
        try:
            await video.click(timeout=5000)
        except Exception:
            await page.mouse.click(640, 360)
        await page.wait_for_timeout(1000)

    print(f"  [{nombre}] Video reproduciendo a {speed}x")
    return frame, True


async def _iniciar_grabacion(frame, nombre: str) -> bool:
    """Inicia MediaRecorder usando captureStream() en el video."""
    try:
        result = await frame.evaluate("""
            () => {
                const video = document.querySelector('video');
                if (!video) return {ok: false, error: 'no video element'};

                try {
                    const stream = video.captureStream();
                    const recorder = new MediaRecorder(stream, {
                        mimeType: 'video/webm;codecs=vp8,opus',
                        videoBitsPerSecond: 2500000
                    });

                    window._rec_chunks = [];
                    window._rec_done = false;
                    window._rec_error = null;

                    recorder.ondataavailable = (e) => {
                        if (e.data.size > 0) window._rec_chunks.push(e.data);
                    };

                    recorder.onstop = () => {
                        window._rec_done = true;
                    };

                    recorder.onerror = (e) => {
                        window._rec_error = e.message || 'recorder error';
                        window._rec_done = true;
                    };

                    // Cuando el video termine, parar el recorder
                    video.addEventListener('ended', () => {
                        if (recorder.state === 'recording') {
                            recorder.stop();
                        }
                    }, {once: true});

                    window._recorder = recorder;
                    recorder.start(1000); // Chunk cada segundo

                    return {ok: true, error: null};
                } catch(e) {
                    return {ok: false, error: e.message};
                }
            }
        """)

        if result["ok"]:
            print(f"  [{nombre}] MediaRecorder iniciado (capturando video + audio)")
            return True
        else:
            print(f"  [{nombre}] ERROR MediaRecorder: {result['error']}")
            return False

    except Exception as e:
        print(f"  [{nombre}] ERROR al iniciar grabacion: {e}")
        return False


async def _esperar_grabacion(frame, page, nombre: str, test_mode: bool = False):
    """Espera a que el video termine y la grabacion se complete."""
    elapsed = 0
    interval = 5000
    max_ms = (TEST_DURACION_SEG * 1000) if test_mode else TIMEOUT_VIDEO_MS

    while elapsed < max_ms:
        await page.wait_for_timeout(interval)
        elapsed += interval

        try:
            state = await frame.evaluate("""
                () => {
                    const v = document.querySelector('video');
                    const done = window._rec_done || false;
                    const error = window._rec_error;
                    const chunks = window._rec_chunks ? window._rec_chunks.length : 0;
                    if (!v) return {done, error, chunks, current: 0, duration: 0, paused: true};
                    return {
                        done,
                        error,
                        chunks,
                        current: v.currentTime,
                        duration: v.duration || 0,
                        paused: v.paused,
                        ended: v.ended
                    };
                }
            """)

            if state.get("error"):
                print(f"  [{nombre}] ERROR en grabacion: {state['error']}")
                return False

            if state["done"]:
                print(f"  [{nombre}] Grabacion completada ({state['chunks']} chunks)")
                return True

            duration = state["duration"]
            current = state["current"]

            if duration > 0:
                pct = (current / duration) * 100
                if elapsed % 30000 < interval:
                    print(f"  [{nombre}] {pct:.0f}% ({current:.0f}s / {duration:.0f}s) - {state['chunks']} chunks")
            elif elapsed % 30000 < interval:
                print(f"  [{nombre}] Esperando datos... ({state['chunks']} chunks)")

            # Si esta pausado, hacer clic para reanudar
            if state["paused"] and not state.get("ended", False):
                try:
                    _, video_el = await _encontrar_frame_con_video(page)
                    if video_el:
                        await video_el.click(timeout=3000)
                except Exception:
                    await page.mouse.click(640, 360)

        except Exception:
            pass

    # Parar la grabacion manualmente
    try:
        await frame.evaluate("""
            () => {
                if (window._recorder && window._recorder.state === 'recording') {
                    window._recorder.stop();
                }
            }
        """)
        await page.wait_for_timeout(1000)
    except Exception:
        pass

    if test_mode:
        print(f"  [{nombre}] Test de {TEST_DURACION_SEG}s completado.")
    else:
        print(f"  [{nombre}] Timeout alcanzado.")
    return True


async def _guardar_grabacion(frame, destino: str, nombre: str):
    """Lee el blob grabado en chunks y lo guarda a disco."""
    try:
        # Obtener tamano total del blob
        total_size = await frame.evaluate("""
            async () => {
                const blob = new Blob(window._rec_chunks, {type: 'video/webm'});
                window._rec_blob = blob;
                return blob.size;
            }
        """)

        if not total_size or total_size == 0:
            print(f"  [{nombre}] ERROR: La grabacion esta vacia (0 bytes)")
            return False

        total_mb = total_size / (1024 * 1024)
        print(f"  [{nombre}] Guardando {total_mb:.1f} MB...")

        # Leer blob en chunks de 2MB y escribir a disco
        with open(destino, 'wb') as f:
            offset = 0
            while offset < total_size:
                end = min(offset + CHUNK_SIZE, total_size)
                b64_data = await frame.evaluate(f"""
                    async () => {{
                        const slice = window._rec_blob.slice({offset}, {end});
                        const buffer = await slice.arrayBuffer();
                        const bytes = new Uint8Array(buffer);
                        let binary = '';
                        for (let i = 0; i < bytes.length; i += 8192) {{
                            const chunk = bytes.subarray(i, Math.min(i + 8192, bytes.length));
                            binary += String.fromCharCode.apply(null, chunk);
                        }}
                        return btoa(binary);
                    }}
                """)
                f.write(base64.b64decode(b64_data))
                offset = end

                # Progreso cada 10MB
                if offset % (10 * 1024 * 1024) < CHUNK_SIZE:
                    pct = (offset / total_size) * 100
                    print(f"  [{nombre}] Guardando... {pct:.0f}%")

        size_mb = os.path.getsize(destino) / (1024 * 1024)
        print(f"  [{nombre}] Guardado: {destino} ({size_mb:.1f} MB)")
        return True

    except Exception as e:
        print(f"  [{nombre}] ERROR al guardar: {e}")
        return False


async def _convertir_a_mp4(webm_path: str, nombre: str):
    """Convierte .webm a .mp4 con ffmpeg (agrega metadata seekable + formato universal)."""
    mp4_path = webm_path.replace(".webm", ".mp4")
    print(f"  [{nombre}] Convirtiendo a MP4...")

    async def _run_ffmpeg(args: list[str], timeout_min: int = 15) -> bool:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_min * 60)
            if proc.returncode == 0 and os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 0:
                return True
            return False
        except asyncio.TimeoutError:
            proc.kill()
            print(f"  [{nombre}] ffmpeg timeout ({timeout_min} min)")
            return False

    # Intento 1: copy video, solo re-encode audio (rapido)
    ok = await _run_ffmpeg([
        "-y", "-i", webm_path,
        "-c:v", "copy", "-c:a", "aac",
        "-movflags", "+faststart",
        mp4_path,
    ], timeout_min=10)

    # Intento 2: re-encode completo con ultrafast (mas lento pero mas compatible)
    if not ok:
        print(f"  [{nombre}] Reintentando con re-encode...")
        ok = await _run_ffmpeg([
            "-y", "-i", webm_path,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            mp4_path,
        ], timeout_min=30)

    if ok:
        os.remove(webm_path)
        size_mb = os.path.getsize(mp4_path) / (1024 * 1024)
        print(f"  [{nombre}] MP4 listo: {mp4_path} ({size_mb:.1f} MB)")
    else:
        # Limpiar mp4 fallido si existe
        if os.path.exists(mp4_path):
            os.remove(mp4_path)
        print(f"  [{nombre}] No se pudo convertir a MP4, se conserva: {webm_path}")


async def grabar_clase(url: str, nombre: str, perfil_dir: str, carpeta_salida: str, semaforo: asyncio.Semaphore):
    """Flujo completo: abrir, reproducir, grabar, guardar."""
    from playwright.async_api import async_playwright

    async with semaforo:
        print(f"  [{nombre}] Abriendo pagina...")

        perfil_copia = os.path.join(carpeta_salida, f"_profile_{nombre}")
        if os.path.exists(perfil_copia):
            shutil.rmtree(perfil_copia)
        shutil.copytree(perfil_dir, perfil_copia)

        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    perfil_copia,
                    headless=False,
                    viewport={"width": 1280, "height": 720},
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--autoplay-policy=no-user-gesture-required",
                        "--window-position=0,0",
                    ],
                )

                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(5000)

                # 1. Encontrar y reproducir el video
                frame, ok = await _iniciar_video(page, nombre)
                if not ok:
                    print(f"  [{nombre}] ERROR: No se pudo encontrar/reproducir el video.")
                    await context.close()
                    return

                # 2. Iniciar MediaRecorder
                rec_ok = await _iniciar_grabacion(frame, nombre)
                if not rec_ok:
                    print(f"  [{nombre}] ERROR: No se pudo iniciar la grabacion.")
                    await context.close()
                    return

                # 3. Esperar a que termine
                test_mode = "--test" in sys.argv
                await _esperar_grabacion(frame, page, nombre, test_mode=test_mode)

                # 4. Guardar el archivo
                destino = os.path.join(carpeta_salida, f"{nombre}.webm")
                if os.path.exists(destino):
                    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                    destino = os.path.join(carpeta_salida, f"{nombre}_{ts}.webm")

                guardado = await _guardar_grabacion(frame, destino, nombre)

                # Limpiar memoria del navegador
                try:
                    await frame.evaluate("""
                        () => {
                            window._rec_chunks = null;
                            window._rec_blob = null;
                            window._recorder = null;
                        }
                    """)
                except Exception:
                    pass

                await context.close()

                # 5. Convertir a MP4 (seekable, con metadata)
                if guardado:
                    await _convertir_a_mp4(destino, nombre)

        except Exception as e:
            print(f"  [{nombre}] ERROR general: {e}")
        finally:
            shutil.rmtree(perfil_copia, ignore_errors=True)

        print(f"  [{nombre}] Completado!")


async def main():
    print("=" * 60)
    print("  GRABADOR AUTOMATICO DE CLASES - Google Drive")
    print("=" * 60)

    links = leer_links(ARCHIVO_LINKS)
    if not links:
        print("No hay links validos en links.txt")
        sys.exit(1)

    if "--test" in sys.argv:
        links = links[:1]
        print(f"\n** MODO PRUEBA: solo 1 clase **")

    print(f"\nClases a grabar: {len(links)}")
    for entry in links:
        print(f"  - {entry['nombre']}: {entry['url'][:60]}...")

    carpeta = os.path.join(os.path.dirname(os.path.abspath(__file__)), CARPETA_SALIDA)
    os.makedirs(carpeta, exist_ok=True)

    perfil_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), PERFIL_NAVEGADOR)

    if not os.path.exists(perfil_dir):
        await login_google(perfil_dir)
    else:
        print("\nSesion de Google encontrada (usa --login para re-iniciar sesion).")

    if "--login" in sys.argv:
        await login_google(perfil_dir)

    print(f"\nIniciando grabacion ({MAX_PARALELO} en paralelo, a {VELOCIDAD}x)...")
    print("-" * 60)

    semaforo = asyncio.Semaphore(MAX_PARALELO)
    tareas = [
        grabar_clase(entry["url"], entry["nombre"], perfil_dir, carpeta, semaforo)
        for entry in links
    ]
    await asyncio.gather(*tareas)

    print("\n" + "=" * 60)
    print("  TODAS LAS GRABACIONES COMPLETADAS!")
    print(f"  Archivos en: {os.path.abspath(carpeta)}")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
