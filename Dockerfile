FROM python:3.11-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE 1
ENV PYTHONUNBUFFERED 1
# Agar Hugging Face bisa membuat cache model di direktori dengan permission yang tepat
ENV TORCH_HOME=/app/.cache/torch 

WORKDIR /app

# Install system dependencies (jika masih diperlukan oleh library tertentu)
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install dependencies
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

# Create cache directory & give permissions for Hugging Face user (ID 1000)
RUN mkdir -p /app/.cache/torch && chmod -R 777 /app/.cache

# Copy project
COPY . /app/

# Set permission untuk user Hugging Face
RUN useradd -m -u 1000 user
USER user

# Expose Hugging Face default port
EXPOSE 7860

# Run Gunicorn
CMD ["gunicorn", "core.wsgi:application", "--bind", "0.0.0.0:7860", "--workers", "2", "--threads", "4", "--timeout", "120"]