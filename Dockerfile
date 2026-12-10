# Works on Render, Railway, Fly and Hugging Face Spaces (Docker SDK, port 7860).
FROM python:3.12-slim
RUN useradd -m -u 1000 user
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY nightwatch ./nightwatch
USER user
ENV PORT=7860
EXPOSE 7860
CMD ["sh", "-c", "uvicorn nightwatch.app:app --host 0.0.0.0 --port ${PORT} --workers 1"]
