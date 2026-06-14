from pathlib import Path

import cv2


BASE_DIR = Path(__file__).resolve().parent
KNOWN_IMAGE_PATH = BASE_DIR / "known_person.jpg"
KNOWN_PERSON_NAME = "Ali"
FACE_SIZE = (160, 160)
MATCH_THRESHOLD = 0.55


def load_face_detector():
    detector = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    if detector.empty():
        raise RuntimeError("Failed to load Haar cascade face detector.")
    return detector


def extract_largest_face(gray_image, detector):
    faces = detector.detectMultiScale(
        gray_image,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(30, 30),
    )
    if len(faces) == 0:
        return None

    x, y, w, h = max(faces, key=lambda face: face[2] * face[3])
    face_region = gray_image[y:y + h, x:x + w]
    face_region = cv2.equalizeHist(face_region)
    return cv2.resize(face_region, FACE_SIZE)


def load_known_face(detector):
    known_image = cv2.imread(str(KNOWN_IMAGE_PATH))
    if known_image is None:
        raise FileNotFoundError(
            f"Could not read '{KNOWN_IMAGE_PATH.name}'. Place the image next to this script."
        )

    gray_image = cv2.cvtColor(known_image, cv2.COLOR_BGR2GRAY)
    known_face = extract_largest_face(gray_image, detector)
    if known_face is None:
        raise ValueError(
            f"No face found in '{KNOWN_IMAGE_PATH.name}'. Use a clear front-facing photo."
        )
    return known_face


def compare_faces(known_face, candidate_face):
    score = cv2.matchTemplate(candidate_face, known_face, cv2.TM_CCOEFF_NORMED)[0][0]
    return score


def main():
    detector = load_face_detector()

    try:
        known_face = load_known_face(detector)
    except (FileNotFoundError, ValueError, RuntimeError) as error:
        print(error)
        raise SystemExit(1) from error

    video_capture = cv2.VideoCapture(0)
    if not video_capture.isOpened():
        print("Failed to open webcam.")
        raise SystemExit(1)

    while True:
        ret, frame = video_capture.read()
        if not ret:
            print("Failed to capture frame from webcam.")
            break

        gray_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = detector.detectMultiScale(
            gray_frame,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(30, 30),
        )

        for (x, y, w, h) in faces:
            face_region = gray_frame[y:y + h, x:x + w]
            face_region = cv2.equalizeHist(face_region)
            face_region = cv2.resize(face_region, FACE_SIZE)

            score = compare_faces(known_face, face_region)
            name = KNOWN_PERSON_NAME if score >= MATCH_THRESHOLD else "Unknown"
            color = (0, 255, 0) if name == KNOWN_PERSON_NAME else (0, 0, 255)

            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            cv2.rectangle(frame, (x, y + h - 35), (x + w, y + h), color, cv2.FILLED)
            cv2.putText(
                frame,
                f"{name} {score:.2f}",
                (x + 6, y + h - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (255, 255, 255),
                2,
            )

        cv2.imshow("Face Recognition", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    video_capture.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()