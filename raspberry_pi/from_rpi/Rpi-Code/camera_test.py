import cv2
import time

camera = cv2.VideoCapture("/dev/video0", cv2.CAP_V4L2)

if not camera.isOpened():
    print("ERROR: Could not open camera")
    exit()

# Use MJPEG because this camera supports it at 1280x720
camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
camera.set(cv2.CAP_PROP_FPS, 30)

print("Camera started!")
print("Resolution:", 
      int(camera.get(cv2.CAP_PROP_FRAME_WIDTH)),
      "x",
      int(camera.get(cv2.CAP_PROP_FRAME_HEIGHT)))

time.sleep(2)

ret, frame = camera.read()

if ret:
    filename = "test_capture.jpg"
    cv2.imwrite(filename, frame)
    print(f"Photo captured successfully: {filename}")
else:
    print("ERROR: Could not capture frame")

camera.release()