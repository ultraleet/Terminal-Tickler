FROM python:3.12-slim
WORKDIR /app
COPY requirements-hub.txt .
RUN pip install --no-cache-dir -r requirements-hub.txt
COPY common.py imaging.py hub_bot.py ./
USER nobody
EXPOSE 7777
CMD ["python", "-u", "hub_bot.py", "--config", "/config/config.toml"]
