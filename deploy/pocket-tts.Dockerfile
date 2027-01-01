# The voice. It uses the CPU build of PyTorch, which is several gigabytes smaller.
FROM python:3.12-slim
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
# Pocket TTS 4.0.1 stops at the start with tokenizers 1.0, so the versions it was made with stay.
RUN pip install --no-cache-dir pocket-tts==4.0.1 "tokenizers==0.23.2" "huggingface-hub==1.32.0"
RUN useradd --create-home app && mkdir /models && chown app /models
ENV HF_HOME=/models
USER app
EXPOSE 8001
CMD ["pocket-tts", "serve", "--language", "english_7m_2026-10", "--host", "0.0.0.0", "--port", "8001"]
