FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY parser ./parser
COPY app ./app

ENV PYTHONUNBUFFERED=1
EXPOSE 5000

CMD ["python", "-m", "flask", "--app", "app.server", "run", "--host", "0.0.0.0", "--port", "5000"]
