// [INPUT] AVFoundation camera capture and QR code metadata output.
// [OUTPUT] `QRScannerSheet` and `QRScannerViewController` delivering scanned pairing link strings.
// [POS] Native QR scanner sheet; simulator/unavailable/denied states fall back to manual paste instructions.

import AVFoundation
import SwiftUI
import UIKit

private enum CameraAccessState {
    case checking
    case authorized
    case denied
    case unavailable
}

struct QRScannerSheet: View {
    let onScanned: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var accessState: CameraAccessState = .checking

    init(onScanned: @escaping (String) -> Void) {
        self.onScanned = onScanned
    }

    var body: some View {
        NavigationStack {
            Group {
                switch accessState {
                case .checking:
                    ProgressView("Checking camera access…")
                case .authorized:
                    QRScannerRepresentable(onScanned: onScanned)
                        .ignoresSafeArea()
                case .denied:
                    ContentUnavailableView {
                        Label("Camera unavailable", systemImage: "camera.fill")
                    } description: {
                        Text("Allow camera access in Settings, or paste the pairing link manually.")
                    }
                case .unavailable:
                    ContentUnavailableView {
                        Label("Scanner unavailable", systemImage: "qrcode.viewfinder")
                    } description: {
                        Text("This device has no camera. Paste the pairing link in Settings instead.")
                    }
                }
            }
            .navigationTitle("Scan pairing QR")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
            }
            .task {
                await checkAccess()
            }
        }
    }

    private func checkAccess() async {
        guard AVCaptureDevice.default(for: .video) != nil else {
            accessState = .unavailable
            return
        }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            accessState = .authorized
        case .notDetermined:
            let granted = await withCheckedContinuation { continuation in
                AVCaptureDevice.requestAccess(for: .video) { allowed in
                    continuation.resume(returning: allowed)
                }
            }
            accessState = granted ? .authorized : .denied
        case .denied, .restricted:
            accessState = .denied
        @unknown default:
            accessState = .denied
        }
    }
}

private struct QRScannerRepresentable: UIViewControllerRepresentable {
    let onScanned: (String) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(onScanned: onScanned)
    }

    func makeUIViewController(context: Context) -> QRScannerViewController {
        let controller = QRScannerViewController()
        controller.metadataDelegate = context.coordinator
        return controller
    }

    func updateUIViewController(_ uiViewController: QRScannerViewController, context: Context) {}

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        private let onScanned: (String) -> Void
        private var handled = false

        init(onScanned: @escaping (String) -> Void) {
            self.onScanned = onScanned
        }

        func metadataOutput(
            _ output: AVCaptureMetadataOutput,
            didOutput metadataObjects: [AVMetadataObject],
            from connection: AVCaptureConnection
        ) {
            guard !handled,
                  let code = metadataObjects.first as? AVMetadataMachineReadableCodeObject,
                  code.type == .qr,
                  let value = code.stringValue,
                  !value.isEmpty
            else { return }
            handled = true
            DispatchQueue.main.async { [onScanned] in
                onScanned(value)
            }
        }
    }
}

final class QRScannerViewController: UIViewController {
    weak var metadataDelegate: AVCaptureMetadataOutputObjectsDelegate?
    private let session = AVCaptureSession()
    private var previewLayer: AVCaptureVideoPreviewLayer?

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        guard let device = AVCaptureDevice.default(for: .video),
              let input = try? AVCaptureDeviceInput(device: device),
              session.canAddInput(input)
        else { return }
        session.beginConfiguration()
        session.addInput(input)
        let output = AVCaptureMetadataOutput()
        if session.canAddOutput(output) {
            session.addOutput(output)
            if let delegate = metadataDelegate {
                output.setMetadataObjectsDelegate(delegate, queue: .main)
            }
            if output.availableMetadataObjectTypes.contains(.qr) {
                output.metadataObjectTypes = [.qr]
            }
        }
        session.commitConfiguration()
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        view.layer.addSublayer(layer)
        previewLayer = layer
        DispatchQueue.global(qos: .userInitiated).async { [session] in
            if !session.isRunning {
                session.startRunning()
            }
        }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        previewLayer?.frame = view.bounds
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        stopSession()
    }

    deinit {
        stopSession()
    }

    private func stopSession() {
        if session.isRunning {
            session.stopRunning()
        }
    }
}
