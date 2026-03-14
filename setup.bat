@echo off
echo Instalando dependencias...
pip install playwright aiohttp
echo.
echo Instalando navegador Chromium...
python -m playwright install chromium
echo.
echo Listo! Ya puedes usar el grabador.
echo Edita links.txt con tus links de Google Drive y ejecuta: python grabar.py
pause
