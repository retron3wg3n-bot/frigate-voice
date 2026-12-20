# FILE: sign_reader.py - reads printed signs for the "read the sign" voice command.
"""Reads printed text (signs, room numbers) from a camera frame with Tesseract OCR."""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Lets picture bytes in memory be opened like a file.
import io
# For writing log messages.
import logging

# The sign reading settings.
from .config import SignCfg

# This file's logger.
log = logging.getLogger(__name__)


# Turns a camera picture into text.
class SignReader:
    # Prepare the reader; fails here if the OCR packages are missing.
    def __init__(self, cfg: SignCfg):
        # Keep the settings.
        self.cfg = cfg
        # Check that the Tesseract library is installed.
        import pytesseract  # noqa: F401  (optional dependency; fail early)
        # Check that the picture library (Pillow) is installed.
        from PIL import Image  # noqa: F401
        # If the user gave Tesseract's location...
        if cfg.tesseract_cmd:
            # ...tell the library to use it.
            pytesseract.pytesseract.tesseract_cmd = cfg.tesseract_cmd

    # Read the words in one JPEG picture.
    def read(self, jpeg: bytes) -> str:
        """Returns the text found (possibly empty)."""
        # The text recognition library.
        import pytesseract
        # The picture editing tools.
        from PIL import Image, ImageOps

        # Open the picture and make it greyscale, which is easier to read text from.
        img = Image.open(io.BytesIO(jpeg)).convert("L")
        # Get its width and height in pixels.
        w, h = img.size
        # Keep only the middle 60% of the picture.
        img = img.crop((int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8)))  # where the user faces
        # If the result is small...
        if img.width < 1500:
            # ...double its size, since Tesseract reads bigger letters better.
            img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        # Boost the contrast so letters stand out.
        img = ImageOps.autocontrast(img)
        # Run the recognition; "--psm 6" means "expect one block of text". Gives each word and its confidence.
        data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
        # Build the list of words to keep...
        words = [
            # ...going through each word with its confidence...
            w for w, c in zip(data["text"], data["conf"])
            # ...keeping it if it isn't blank and is confident enough.
            if w.strip() and float(c) >= self.cfg.min_confidence
        ]
        # Join the first few words into one sentence to be spoken.
        return " ".join(words[: self.cfg.max_words])
