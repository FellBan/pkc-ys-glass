FROM python:3.10-slim
COPY PKCYsManage ./app
WORKDIR /app
RUN mkdir -p /data
VOLUME ["/data"]
ENV PKC_DATA_DIR=/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
EXPOSE 39900
CMD ["python", "main.py"]
