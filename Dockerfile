FROM python:3.12-slim

WORKDIR /app
COPY . /app
ENV PYTHONUNBUFFERED=1
ENV PORT=8777

EXPOSE 8777
CMD ["sh", "-c", "python -m player.server --port ${PORT} --host 0.0.0.0 --panel examples/night_panel.html"]
