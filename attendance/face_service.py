import base64
import binascii
from io import BytesIO

from PIL import Image
import torch
from facenet_pytorch import MTCNN, InceptionResnetV1


device = torch.device('cpu')
MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_CONTENT_TYPES = {'image/jpeg', 'image/png', 'image/webp'}

mtcnn = None
resnet = None


def get_face_models():
    global mtcnn, resnet
    if mtcnn is None:
        mtcnn = MTCNN(keep_all=False, device=device)
    if resnet is None:
        resnet = InceptionResnetV1(pretrained='vggface2').eval().to(device)
    return mtcnn, resnet


def decode_base64_image(base64_string):
    if "base64," in base64_string:
        base64_string = base64_string.split(",")[1]
    try:
        image_data = base64.b64decode(base64_string, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('Format gambar base64 tidak valid.')

    if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError('Ukuran gambar maksimal 5MB.')

    image_buffer = BytesIO(image_data)
    try:
        image = Image.open(image_buffer)
        image.verify()
    except Exception:
        raise ValueError('File gambar tidak valid.')

    return Image.open(BytesIO(image_data)).convert('RGB')


def validate_uploaded_image(uploaded_file):
    if uploaded_file.size > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError('Ukuran foto maksimal 5MB.')

    if uploaded_file.content_type not in ALLOWED_IMAGE_CONTENT_TYPES:
        raise ValueError('Format foto harus JPG, PNG, atau WebP.')

    try:
        image = Image.open(uploaded_file)
        image.verify()
    except Exception:
        raise ValueError('File foto tidak valid.')
    finally:
        uploaded_file.seek(0)
