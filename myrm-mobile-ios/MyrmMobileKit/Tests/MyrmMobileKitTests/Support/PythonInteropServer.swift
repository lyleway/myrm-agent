// [INPUT] `myrm-mobile-core/tests/support/e2ee_interop_server.py`, a Python interpreter and the server checkout.
// [OUTPUT] `PythonInteropServer` spawning and stopping the real FastAPI E2EE test server on loopback.
// [POS] Test-only process harness for Swift -> UniFFI -> Rust -> Python interoperability tests.

import Darwin
import Foundation
import MyrmMobileKit

enum PythonInteropServerError: Error, LocalizedError {
    case missingScript(String)
    case missingServerRoot(String)
    case missingPython
    case spawnFailed(String)
    case notReady(String)
    case unhealthy(String)

    var errorDescription: String? {
        switch self {
        case .missingScript(let path):
            return "Interop server script not found: \(path)"
        case .missingServerRoot(let path):
            return "myrm-agent-server checkout not found: \(path)"
        case .missingPython:
            return "No Python interpreter with interop dependencies; set MYRM_MOBILE_PYTHON."
        case .spawnFailed(let detail):
            return "Failed to spawn Python interop server: \(detail)"
        case .notReady(let detail):
            return "Python interop server did not print READY: \(detail)"
        case .unhealthy(let detail):
            return "Python interop server health check failed: \(detail)"
        }
    }
}

final class PythonInteropServer {
    let baseURL: String
    let desktopPublicKeyB64: String
    let port: Int
    let dataDir: URL
    private let process: Process
    private let stdoutPipe: Pipe
    private var stopped = false

    private init(
        process: Process,
        stdoutPipe: Pipe,
        port: Int,
        desktopPublicKeyB64: String,
        dataDir: URL
    ) {
        self.process = process
        self.stdoutPipe = stdoutPipe
        self.port = port
        self.desktopPublicKeyB64 = desktopPublicKeyB64
        self.dataDir = dataDir
        self.baseURL = "http://127.0.0.1:\(port)"
    }

    static func start() async throws -> PythonInteropServer {
        let repoRoot = Self.repoRoot()
        let script = repoRoot.appendingPathComponent("myrm-mobile-core/tests/support/e2ee_interop_server.py")
        guard FileManager.default.isReadableFile(atPath: script.path) else {
            throw PythonInteropServerError.missingScript(script.path)
        }
        let serverRoot = Self.serverRoot(repoRoot: repoRoot)
        guard FileManager.default.fileExists(atPath: serverRoot.path) else {
            throw PythonInteropServerError.missingServerRoot(serverRoot.path)
        }
        let python = try Self.resolvePython(repoRoot: repoRoot)
        let port = try Self.freePort()
        let dataDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("myrm-mobile-ios-interop-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)

        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [
            script.path,
            "--port", String(port),
            "--server-root", serverRoot.path,
            "--data-dir", dataDir.path,
        ]
        let stdoutPipe = Pipe()
        process.standardOutput = stdoutPipe
        process.standardError = FileHandle.standardError
        do {
            try process.run()
        } catch {
            try? FileManager.default.removeItem(at: dataDir)
            throw PythonInteropServerError.spawnFailed(error.localizedDescription)
        }
        let line = try readReadyLine(from: stdoutPipe)
        guard line.hasPrefix("READY ") else {
            process.terminate()
            process.waitUntilExit()
            try? FileManager.default.removeItem(at: dataDir)
            throw PythonInteropServerError.notReady(String(line.prefix(200)))
        }
        let key = String(line.dropFirst("READY ".count)).trimmingCharacters(in: .whitespacesAndNewlines)
        let server = PythonInteropServer(
            process: process,
            stdoutPipe: stdoutPipe,
            port: port,
            desktopPublicKeyB64: key,
            dataDir: dataDir
        )
        try await server.waitUntilHealthy()
        return server
    }

    func url(_ path: String) -> String {
        "\(baseURL)\(path)"
    }

    func makePairToken(
        chatID: String = "chat-live",
        purpose: String = "mobile_hub",
        jti: String = "interop-jti"
    ) -> String {
        let payload: [String: JSONValue] = [
            "chat_id": .string(chatID),
            "purpose": .string(purpose),
            "exp": .integer(1_900_000_000),
            "iat": .integer(1_799_996_400),
            "jti": .string(jti),
        ]
        let data = (try? JSONEncoder().encode(payload)) ?? Data("{}".utf8)
        return Self.base64URL(data) + ".signature"
    }

    func pairingLink(token: String) -> String {
        "\(baseURL)/mobile#e2ee=\(desktopPublicKeyB64)&pair=\(token)"
    }

    @discardableResult
    func postRaw(_ path: String) async throws -> Int {
        var request = URLRequest(url: URL(string: baseURL + path)!)
        request.httpMethod = "POST"
        let (_, response) = try await URLSession.shared.data(for: request)
        return (response as? HTTPURLResponse)?.statusCode ?? 0
    }

    func stop() {
        guard !stopped else { return }
        stopped = true
        if process.isRunning {
            process.terminate()
            let killer = ProcessKiller(process)
            DispatchQueue.global().asyncAfter(deadline: .now() + 3) {
                killer.killIfRunning()
            }
            process.waitUntilExit()
        }
        stdoutPipe.fileHandleForReading.closeFile()
        try? FileManager.default.removeItem(at: dataDir)
    }

    deinit {
        stop()
    }

    private func waitUntilHealthy() async throws {
        let deadline = Date().addingTimeInterval(20)
        var lastError = "timeout"
        while Date() < deadline {
            do {
                let (_, response) = try await URLSession.shared.data(
                    from: URL(string: baseURL + "/healthz")!
                )
                if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    return
                }
            } catch {
                lastError = error.localizedDescription
            }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        stop()
        throw PythonInteropServerError.unhealthy(lastError)
    }

    private static func readReadyLine(from pipe: Pipe) throws -> String {
        let handle = pipe.fileHandleForReading
        var buffer = Data()
        let deadline = Date().addingTimeInterval(20)
        while Date() < deadline {
            var descriptor = pollfd(
                fd: handle.fileDescriptor,
                events: Int16(POLLIN),
                revents: 0
            )
            let ready = poll(&descriptor, 1, 200)
            if ready == 0 {
                continue
            }
            if ready < 0 {
                if errno == EINTR {
                    continue
                }
                break
            }
            let interesting = Int16(POLLIN | POLLHUP | POLLERR)
            guard (descriptor.revents & interesting) != 0 else { continue }
            let chunk = handle.availableData
            if chunk.isEmpty {
                break
            }
            buffer.append(chunk)
            if let newline = buffer.firstIndex(of: 0x0A) {
                let lineData = buffer.subdata(in: buffer.startIndex..<newline)
                return String(decoding: lineData, as: UTF8.self)
            }
        }
        throw PythonInteropServerError.notReady(String(decoding: buffer, as: UTF8.self))
    }

    private static func repoRoot() -> URL {
        if let env = ProcessInfo.processInfo.environment["MYRM_MOBILE_REPO_ROOT"], !env.isEmpty {
            return URL(fileURLWithPath: env)
        }
        var url = URL(fileURLWithPath: #filePath)
        for _ in 0..<6 {
            url = url.deletingLastPathComponent()
        }
        return url
    }

    private static func serverRoot(repoRoot: URL) -> URL {
        if let env = ProcessInfo.processInfo.environment["MYRM_MOBILE_SERVER_ROOT"], !env.isEmpty {
            return URL(fileURLWithPath: env)
        }
        return repoRoot.appendingPathComponent("myrm-agent-server")
    }

    private static func resolvePython(repoRoot: URL) throws -> String {
        if let env = ProcessInfo.processInfo.environment["MYRM_MOBILE_PYTHON"], !env.isEmpty {
            return env
        }
        let candidates = [
            repoRoot.appendingPathComponent("myrm-agent-server/.venv/bin/python").path,
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        if let match = candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) {
            return match
        }
        throw PythonInteropServerError.missingPython
    }

    private static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private static func freePort() throws -> Int {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard descriptor >= 0 else {
            throw PythonInteropServerError.spawnFailed("socket() failed")
        }
        defer { close(descriptor) }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = 0
        address.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let bindResult = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPointer in
                bind(descriptor, sockPointer, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else {
            throw PythonInteropServerError.spawnFailed("bind() failed")
        }
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameResult = withUnsafeMutablePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPointer in
                getsockname(descriptor, sockPointer, &length)
            }
        }
        guard nameResult == 0 else {
            throw PythonInteropServerError.spawnFailed("getsockname() failed")
        }
        return Int(UInt16(bigEndian: address.sin_port))
    }
}


private final class ProcessKiller: @unchecked Sendable {
    private let process: Process

    init(_ process: Process) {
        self.process = process
    }

    func killIfRunning() {
        if process.isRunning {
            kill(process.processIdentifier, SIGKILL)
        }
    }
}
