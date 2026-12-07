FROM chetan1111/botasaurus:chrome-151

ENV PYTHONUNBUFFERED=1
# Never open debug prompts/devtools on crash.
ENV ENV=production

COPY requirements.txt .

RUN python -m pip install -r requirements.txt

RUN mkdir app
WORKDIR /app
COPY . /app

EXPOSE 8000

# The image ships real Google Chrome + Xvfb: Dubizzle's listing details sit behind
# Imperva, so the scraper opens Chrome about every 20 minutes to earn its cookies.
# Searches and every other request are plain HTTP.
CMD ["python", "run.py"]
