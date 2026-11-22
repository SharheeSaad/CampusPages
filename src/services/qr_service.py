import io
import base64
import secrets
import qrcode
from qrcode.image.svg import SvgPathImage

def generate_secure_token(length: int = 32) -> str:
    """Generates an unguessable URL-safe cryptographic token (FR-08 / SRS 3.8)."""
    return secrets.token_urlsafe(length)

def generate_qr_svg(token: str) -> str:
    """Generates a standalone SVG string of the QR code for a given token."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
        image_factory=SvgPathImage
    )
    qr.add_data(token)
    qr.make(fit=True)
    img = qr.make_image()
    stream = io.BytesIO()
    img.save(stream)
    return stream.getvalue().decode("utf-8")

def generate_qr_png_base64(token: str) -> str:
    """Generates a base64-encoded PNG data URI for embedding in HTML or JSON."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2
    )
    qr.add_data(token)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="#ffffff")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    b64_data = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64_data}"
