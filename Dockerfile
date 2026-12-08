FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY tracker.py local_settings.py parts_v4.py hybrid_html.py adaptive_browser.py config-v4.json ./
COPY demo/ demo/
CMD ["python","parts_v4.py","--data","/data","watch"]
