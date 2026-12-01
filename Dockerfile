FROM docker.m.daocloud.io/library/python:3.12-slim

WORKDIR /app
COPY . /app
ENV PYTHONUNBUFFERED=1
ENV PORT=3008

EXPOSE 3008
CMD ["sh", "-c", "python -m player.server --port ${PORT} --host 0.0.0.0 --panel examples/night_panel.html"]
