from pathlib import Path

import cv2
import numpy as np

from .models import FaceProfile, User


FACE_SIZE = (160, 160)


class FaceRegistrationError(ValueError):
    pass


def _detector():
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if detector.empty():
        raise FaceRegistrationError("The Haar cascade detector could not be loaded.")
    return detector


def _decode_image(image_bytes):
    image_array = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)
    if image is None:
        raise FaceRegistrationError("The uploaded image could not be decoded.")
    return image


def _extract_face(image_bytes):
    detector = _detector()
    image = _decode_image(image_bytes)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    faces = detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(90, 90))
    if len(faces) == 0:
        raise FaceRegistrationError("No face was detected. Use a clear, front-facing photo.")
    x, y, w, h = max(faces, key=lambda face: face[2] * face[3])
    face = gray[y:y + h, x:x + w]
    face = cv2.equalizeHist(face)
    return cv2.resize(face, FACE_SIZE)


def normalize_and_save_face(image_bytes, destination):
    face = _extract_face(image_bytes)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(destination), face):
        raise FaceRegistrationError("The extracted face could not be saved.")
    return destination


def identify_face(image_bytes, threshold):
    profiles = FaceProfile.query.all()
    if not profiles:
        raise FaceRegistrationError("No registered faces exist yet.")

    samples = []
    labels = []
    for profile in profiles:
        sample = cv2.imread(profile.image_path, cv2.IMREAD_GRAYSCALE)
        if sample is None:
            continue
        samples.append(sample)
        labels.append(profile.user_id)

    if not samples:
        raise FaceRegistrationError("Registered face data is unavailable.")

    recognizer = cv2.face.LBPHFaceRecognizer_create()
    recognizer.train(samples, np.array(labels))

    candidate_face = _extract_face(image_bytes)
    label, confidence = recognizer.predict(candidate_face)
    if confidence > threshold:
        return None, confidence

    return User.query.get(label), confidence