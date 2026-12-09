FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv sync --frozen --no-dev
COPY . .
ENV GYM_BOOKING_DATABASE=/data/gym_booking.sqlite3
VOLUME ["/data"]
EXPOSE 8000
CMD ["uv", "run", "--no-dev", "uvicorn", "gym_booking.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
