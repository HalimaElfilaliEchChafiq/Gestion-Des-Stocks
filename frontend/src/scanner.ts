/** Reads a barcode or QR code from the camera and returns a function that stops it. */

const FORMATS = ["ean_13", "code_128", "qr_code"];
const EVERY_MS = 120;

interface Detector {
  detect: (source: HTMLVideoElement) => Promise<{ rawValue: string }[]>;
}
interface DetectorClass {
  new (options: { formats: string[] }): Detector;
  getSupportedFormats: () => Promise<string[]>;
}

async function builtInDetector(): Promise<Detector | null> {
  const found = (globalThis as { BarcodeDetector?: DetectorClass }).BarcodeDetector;
  if (!found) return null;
  const formats = await found.getSupportedFormats();
  return FORMATS.every((name) => formats.includes(name)) ? new found({ formats: FORMATS }) : null;
}

export async function startScanner(
  video: HTMLVideoElement,
  onCode: (code: string) => void,
): Promise<() => void> {
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } },
  });
  video.srcObject = stream;
  await video.play();
  let active = true;
  // A function, because the camera can be stopped while a frame is being read.
  const isActive = (): boolean => active;
  const stop = (): void => {
    active = false;
    for (const track of stream.getTracks()) track.stop();
    video.srcObject = null;
  };

  const detector = await builtInDetector();
  if (detector) {
    const look = async (): Promise<void> => {
      if (!isActive()) return;
      const codes = await detector.detect(video).catch(() => []);
      const code = codes[0]?.rawValue;
      if (code && isActive()) onCode(code);
      else setTimeout(() => void look(), EVERY_MS);
    };
    void look();
    return stop;
  }

  // Browsers without the built-in reader use ZXing.
  const { BrowserMultiFormatReader } = await import("@zxing/browser");
  const reader = new BrowserMultiFormatReader();
  const controls = await reader.decodeFromVideoElement(video, (result) => {
    if (result && isActive()) onCode(result.getText());
  });
  return () => {
    controls.stop();
    stop();
  };
}
