import AppKit
import AVFoundation
import CoreImage
import CoreMediaIO
import CryptoKit

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

var arguments = Array(CommandLine.arguments.dropFirst())
let streamJPEG = arguments.first == "--mjpeg"
if streamJPEG { arguments.removeFirst() }
guard arguments.count == 1, !streamJPEG || arguments[0] != "--list" else {
    fail("Usage: iphone-mirror --list | [--mjpeg] CAPTURE_DEVICE_ID")
}

var property = CMIOObjectPropertyAddress(
    mSelector: CMIOObjectPropertySelector(kCMIOHardwarePropertyAllowScreenCaptureDevices),
    mScope: CMIOObjectPropertyScope(kCMIOObjectPropertyScopeGlobal),
    mElement: CMIOObjectPropertyElement(kCMIOObjectPropertyElementMain)
)
var enabled: UInt32 = 1
let status = CMIOObjectSetPropertyData(
    CMIOObjectID(kCMIOObjectSystemObject), &property, 0, nil,
    UInt32(MemoryLayout.size(ofValue: enabled)), &enabled
)
FileHandle.standardError.write(Data("CMIO wired screen capture OSStatus=\(status)\n".utf8))
guard status == noErr else { fail("USB screen discovery: CMIOObjectSetPropertyData returned \(status)") }

func screens() -> [AVCaptureDevice] {
    // Reading the HAL device list starts the asynchronous USB capture discovery.
    let system = CMIOObjectID(kCMIOObjectSystemObject)
    var address = property
    address.mSelector = CMIOObjectPropertySelector(kCMIOHardwarePropertyDevices)
    var size: UInt32 = 0
    if CMIOObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr && size > 0 {
        var devices = [UInt8](repeating: 0, count: Int(size))
        devices.withUnsafeMutableBytes { bytes in
            var used: UInt32 = 0
            _ = CMIOObjectGetPropertyData(system, &address, 0, nil, size, &used, bytes.baseAddress!)
        }
    }
    return AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external], mediaType: .muxed, position: .unspecified
    ).devices.filter { $0.hasMediaType(.muxed) }
}

let deadline = Date().addingTimeInterval(20)
var devices = screens()
while Date() < deadline && (arguments[0] == "--list" ? devices.isEmpty : !devices.contains { $0.uniqueID == arguments[0] }) {
    RunLoop.current.run(until: Date().addingTimeInterval(0.25))
    devices = screens()
}
if arguments[0] == "--list" {
    guard !devices.isEmpty else { fail("No muxed USB screen capture device appeared in 20 seconds.") }
    for device in devices { print("\(device.uniqueID)\t\(device.localizedName)") }
    exit(0)
}
guard let device = devices.first(where: { $0.uniqueID == arguments[0] }) else {
    fail("No muxed USB screen capture device matched the supplied capture ID.")
}

final class FrameMonitor: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private var frames = 0
    private var lastLog = Date.distantPast

    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer, from connection: AVCaptureConnection) {
        frames += 1
        guard Date().timeIntervalSince(lastLog) >= 1,
              let pixel = CMSampleBufferGetImageBuffer(sample) else { return }
        CVPixelBufferLockBaseAddress(pixel, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixel, .readOnly) }
        guard let address = CVPixelBufferGetBaseAddress(pixel) else { return }
        let stride = CVPixelBufferGetBytesPerRow(pixel)
        let width = CVPixelBufferGetWidth(pixel)
        let height = CVPixelBufferGetHeight(pixel)
        var hash = SHA256()
        for row in 0..<height {
            hash.update(bufferPointer: UnsafeRawBufferPointer(start: address.advanced(by: row * stride), count: width * 4))
        }
        lastLog = Date()
        let pts = CMSampleBufferGetPresentationTimeStamp(sample).seconds
        FileHandle.standardError.write(Data("frames=\(frames) pts=\(pts) pixels=\(hash.finalize())\n".utf8))
    }
}

final class JPEGStream: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let context = CIContext()
    private let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
    private var lastFrame = Date.distantPast

    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer, from connection: AVCaptureConnection) {
        let now = Date()
        guard now.timeIntervalSince(lastFrame) >= 0.1,
              let pixel = CMSampleBufferGetImageBuffer(sample),
              let jpeg = context.jpegRepresentation(of: CIImage(cvPixelBuffer: pixel), colorSpace: colorSpace) else { return }
        lastFrame = now
        var length = UInt32(jpeg.count).bigEndian
        let header = withUnsafeBytes(of: &length) { Data($0) }
        do {
            try FileHandle.standardOutput.write(contentsOf: header)
            try FileHandle.standardOutput.write(contentsOf: jpeg)
        } catch {
            fail("Could not write capture stream: \(error)")
        }
    }
}

if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined {
    let completed = DispatchSemaphore(value: 0)
    AVCaptureDevice.requestAccess(for: .video) { _ in completed.signal() }
    let deadline = Date().addingTimeInterval(60)
    while completed.wait(timeout: .now()) == .timedOut && Date() < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.1))
    }
}
guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else {
    fail("macOS camera access is required for the USB screen capture device.")
}

let session = AVCaptureSession()
do {
    let input = try AVCaptureDeviceInput(device: device)
    guard session.canAddInput(input) else { fail("AVFoundation rejected the USB screen input.") }
    session.addInput(input)
} catch { fail("AVCaptureDeviceInput: \(error)") }

let output = AVCaptureVideoDataOutput()
output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
output.alwaysDiscardsLateVideoFrames = true
let delegate: AVCaptureVideoDataOutputSampleBufferDelegate = streamJPEG ? JPEGStream() : FrameMonitor()
guard session.canAddOutput(output) else { fail("AVFoundation rejected the video output.") }
output.setSampleBufferDelegate(delegate, queue: DispatchQueue(label: "mirror.frames"))
session.addOutput(output)

if streamJPEG {
    let errorObserver = NotificationCenter.default.addObserver(
        forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: .main
    ) { notification in fail("AVCaptureSession runtime error: \(String(describing: notification.userInfo?[AVCaptureSessionErrorKey]))") }
    session.startRunning()
    guard session.isRunning else { fail("AVCaptureSession did not start.") }
    withExtendedLifetime((delegate, errorObserver)) { RunLoop.main.run() }
    exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 360, height: 720),
    styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false
)
window.title = device.localizedName
let view = NSView()
view.wantsLayer = true
let preview = AVCaptureVideoPreviewLayer(session: session)
preview.videoGravity = .resizeAspect
view.layer = preview
window.contentView = view
let closeObserver = NotificationCenter.default.addObserver(
    forName: NSWindow.willCloseNotification, object: window, queue: .main
) { _ in NSApplication.shared.terminate(nil) }
let errorObserver = NotificationCenter.default.addObserver(
    forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: .main
) { notification in fail("AVCaptureSession runtime error: \(String(describing: notification.userInfo?[AVCaptureSessionErrorKey]))") }
session.startRunning()
guard session.isRunning else { fail("AVCaptureSession did not start.") }
window.center()
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
withExtendedLifetime(delegate) { app.run() }
