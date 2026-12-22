# App de vistorias da Dominai no Hugging Face Spaces (Docker).
FROM python:3.14-slim

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user sistema/requirements.txt sistema/requirements.txt
RUN pip install --no-cache-dir --user -r sistema/requirements.txt

COPY --chown=user . .
# recria os .docx a partir do texto e para a montagem se algum modelo não abrir
RUN python sistema/modelos_texto.py restaurar modelos_texto modelos
WORKDIR /home/user/app/sistema

EXPOSE 8501
# XSRF desligado: o Space abre o app dentro de um iframe e o envio de arquivos falharia (app sem login)
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", \
     "--server.enableXsrfProtection=false", "--server.enableCORS=false"]
