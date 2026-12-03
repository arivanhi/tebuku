set -eu
cd /home/tebupi/programTebu
python3 -m venv .venv-inference
.venv-inference/bin/python -m pip install --disable-pip-version-check 'numpy>=2.2,<3' 'pillow>=12,<13' 'opencv-python-headless>=4.12,<5' 'ai-edge-litert==2.3.0'
venv/bin/python -m pip install --disable-pip-version-check 'gunicorn>=23,<27' 'whitenoise>=6.8,<7'
.venv-inference/bin/python -m pip check
venv/bin/python -m pip check
.venv-inference/bin/python -m pip freeze > requirements-inference.lock.txt
venv/bin/python -m pip freeze > requirements-web.lock.txt
.venv-inference/bin/python -c 'import cv2,numpy,PIL; from ai_edge_litert.interpreter import Interpreter; print("Inference dependencies import OK")'
