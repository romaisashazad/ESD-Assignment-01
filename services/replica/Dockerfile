FROM python:3.12-slim
WORKDIR /app
COPY replica/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY qr-service/app.py .
COPY grpc-service/server.py grpc-service/qr_pb2.py grpc-service/qr_pb2_grpc.py ./
COPY replica/start.sh .
# Windows checkouts can add carriage returns (CRLF) to the script; remove them.
RUN sed -i 's/\r$//' start.sh && chmod +x start.sh
ENV QR_DB_PATH=/data/qr.db
EXPOSE 5000 50051 8000
CMD ["./start.sh"]
