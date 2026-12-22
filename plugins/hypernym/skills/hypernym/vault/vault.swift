// hypernym-vault: vendor keys that unlock with ONE Touch ID touch per login and never leave this process.
//
//   hypernym-vault init                 make this Mac's vault key in the Secure Enclave (no touch; the key never leaves
//                                       the chip and can only be USED after a touch)
//   hypernym-vault seal NAME HOSTS      read a secret on stdin and seal it, together with the only hosts it may be sent
//                                       to (comma separated), to that key. No touch.
//   hypernym-vault serve                the per-login service (a LaunchAgent): one touch unlocks every sealed secret into
//                                       this process's memory; requests come over a 0600 unix socket.
//
// Requests are one JSON line each: {"op":"status"} | {"op":"unlock"} | {"op":"verify","name","sha256"} |
// {"op":"fetch","name","method","url","headers":{},"body":"<base64>"}. The secret itself is never returned: fetch makes
// the HTTPS request here, adds "Authorization: Bearer <secret>", refuses any host the secret was not sealed with, and
// never follows a redirect. Signed ad hoc with the hardened runtime, so a same-user debugger can't attach to read it.
//
// Test mode (HYPERNYM_VAULT_TEST=1 with HYPERNYM_VAULT_DIR set): a software key instead of the chip, no touch.

import CryptoKit
import Darwin
import Foundation
import LocalAuthentication
import Security

let env = ProcessInfo.processInfo.environment
let testMode = env["HYPERNYM_VAULT_TEST"] == "1" && env["HYPERNYM_VAULT_DIR"] != nil
let base = URL(fileURLWithPath: env["HYPERNYM_VAULT_DIR"] ?? (NSHomeDirectory() + "/.hypernym/vault"))
let keyFile = base.appendingPathComponent("se-key.blob")
let secretsDir = base.appendingPathComponent("secrets")
let socketPath = base.appendingPathComponent("vault.sock").path
let fm = FileManager.default

func die(_ s: String) -> Never { FileHandle.standardError.write((s + "\n").data(using: .utf8)!); exit(1) }

func privateDirs() {
    for d in [base, secretsDir] {
        try? fm.createDirectory(at: d, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        chmod(d.path, 0o700)
    }
}

func writePrivate(_ data: Data, _ url: URL) throws {
    let tmp = url.appendingPathExtension("tmp")
    fm.createFile(atPath: tmp.path, contents: data, attributes: [.posixPermissions: 0o600])
    _ = try fm.replaceItemAt(url, withItemAt: tmp)
    chmod(url.path, 0o600)
}

// ------------------------------------------------------------------ the key

protocol AgreementKey { func shared(with: P256.KeyAgreement.PublicKey) throws -> SharedSecret }
struct ChipKey: AgreementKey {
    let k: SecureEnclave.P256.KeyAgreement.PrivateKey
    func shared(with p: P256.KeyAgreement.PublicKey) throws -> SharedSecret { try k.sharedSecretFromKeyAgreement(with: p) }
}
struct SoftKey: AgreementKey {
    let k: P256.KeyAgreement.PrivateKey
    func shared(with p: P256.KeyAgreement.PublicKey) throws -> SharedSecret { try k.sharedSecretFromKeyAgreement(with: p) }
}

func publicKey() throws -> P256.KeyAgreement.PublicKey {
    let blob = try Data(contentsOf: keyFile)
    if testMode { return try P256.KeyAgreement.PrivateKey(rawRepresentation: blob).publicKey }
    return try SecureEnclave.P256.KeyAgreement.PrivateKey(dataRepresentation: blob).publicKey   // loading needs no touch
}

func makeKey() throws {
    privateDirs()
    if fm.fileExists(atPath: keyFile.path) { print("exists"); return }
    if testMode { try writePrivate(P256.KeyAgreement.PrivateKey().rawRepresentation, keyFile); print("created"); return }
    guard SecureEnclave.isAvailable else { die("no Secure Enclave on this Mac") }
    var err: Unmanaged<CFError>?
    guard let ac = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
                                                   [.privateKeyUsage, .biometryAny], &err) else { die("access control") }
    try writePrivate(SecureEnclave.P256.KeyAgreement.PrivateKey(accessControl: ac).dataRepresentation, keyFile)
    print("created")
}

// ------------------------------------------------------------------ sealing (no touch) and opening (after the touch)

func boxKey(_ shared: SharedSecret, _ epk: Data) -> SymmetricKey {
    shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: epk, sharedInfo: Data("hypernym-vault/1".utf8), outputByteCount: 32)
}

func seal(name: String, hosts: [String], secret: Data) throws {
    let eph = P256.KeyAgreement.PrivateKey()
    let epk = eph.publicKey.x963Representation
    let key = boxKey(try eph.sharedSecretFromKeyAgreement(with: try publicKey()), epk)
    let inner = try JSONSerialization.data(withJSONObject: ["name": name, "hosts": hosts,
                                                            "secret": secret.base64EncodedString()])
    let box = try ChaChaPoly.seal(inner, using: key, authenticating: Data(name.utf8)).combined
    let outer = try JSONSerialization.data(withJSONObject: ["v": 1, "name": name, "epk": epk.base64EncodedString(),
                                                            "box": box.base64EncodedString()])
    privateDirs()
    try writePrivate(outer, secretsDir.appendingPathComponent(name + ".sealed"))
}

struct Secret { let value: Data; let hosts: Set<String> }

func open(with key: AgreementKey) -> [String: Secret] {
    var out: [String: Secret] = [:]
    for f in (try? fm.contentsOfDirectory(at: secretsDir, includingPropertiesForKeys: nil)) ?? []
    where f.pathExtension == "sealed" {
        guard let o = try? JSONSerialization.jsonObject(with: Data(contentsOf: f)) as? [String: Any],
              let name = o["name"] as? String, let epk = Data(base64Encoded: o["epk"] as? String ?? ""),
              let box = Data(base64Encoded: o["box"] as? String ?? ""),
              let pub = try? P256.KeyAgreement.PublicKey(x963Representation: epk),
              let shared = try? key.shared(with: pub),
              let inner = try? ChaChaPoly.open(ChaChaPoly.SealedBox(combined: box), using: boxKey(shared, epk),
                                               authenticating: Data(name.utf8)),
              let i = try? JSONSerialization.jsonObject(with: inner) as? [String: Any],
              i["name"] as? String == name, let hosts = i["hosts"] as? [String],
              let value = Data(base64Encoded: i["secret"] as? String ?? "") else { continue }
        out[name] = Secret(value: value, hosts: Set(hosts.map { $0.lowercased() }))   // hosts come from INSIDE the box
    }
    return out
}

// ------------------------------------------------------------------ the service

var unlocked: [String: Secret]? = nil
var lastPrompt = Date.distantPast

func unlock() -> String {
    if unlocked != nil { return "unlocked" }
    if !fm.fileExists(atPath: keyFile.path) { return "no key" }
    if testMode {
        guard let k = try? P256.KeyAgreement.PrivateKey(rawRepresentation: Data(contentsOf: keyFile)) else { return "error" }
        unlocked = open(with: SoftKey(k: k)); return "unlocked"
    }
    if Date().timeIntervalSince(lastPrompt) < 20 { return "waiting for touch" }
    lastPrompt = Date()
    let ctx = LAContext()
    ctx.localizedFallbackTitle = ""
    let done = DispatchSemaphore(value: 0)
    var ok = false
    ctx.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                       localizedReason: "unlock Hypernym's vendor keys until you restart") { success, _ in
        ok = success; done.signal()
    }
    done.wait()
    guard ok, let blob = try? Data(contentsOf: keyFile),
          let k = try? SecureEnclave.P256.KeyAgreement.PrivateKey(dataRepresentation: blob, authenticationContext: ctx)
    else { return "not unlocked" }
    unlocked = open(with: ChipKey(k: k))
    return "unlocked"
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse,
                    newRequest: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
let session = URLSession(configuration: {
    let c = URLSessionConfiguration.ephemeral
    c.connectionProxyDictionary = [:]
    c.timeoutIntervalForRequest = 30
    return c
}(), delegate: NoRedirect(), delegateQueue: nil)

func fetch(_ r: [String: Any]) -> [String: Any] {
    if unlocked == nil, unlock() != "unlocked" { return ["error": "locked"] }
    guard let name = r["name"] as? String, let s = unlocked?[name] else { return ["error": "no such secret"] }
    guard let u = URL(string: r["url"] as? String ?? ""), u.scheme == "https" || (testMode && u.scheme == "http" && u.host == "127.0.0.1"),
          let host = u.host?.lowercased(), s.hosts.contains(host) else { return ["error": "host not allowed for this secret"] }
    var q = URLRequest(url: u)
    q.httpMethod = (r["method"] as? String ?? "GET").uppercased()
    for (k, v) in r["headers"] as? [String: String] ?? [:] where k.lowercased() != "authorization" {
        q.setValue(v, forHTTPHeaderField: k)
    }
    q.setValue("Bearer " + String(decoding: s.value, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines),
               forHTTPHeaderField: "Authorization")
    if let b = r["body"] as? String { q.httpBody = Data(base64Encoded: b) }
    let done = DispatchSemaphore(value: 0)
    var out: [String: Any] = ["error": "no response"]
    session.dataTask(with: q) { data, resp, err in
        if let h = resp as? HTTPURLResponse {
            out = ["status": h.statusCode, "body": (data ?? Data()).prefix(512 * 1024).base64EncodedString()]
        } else { out = ["error": "unreachable: \(err?.localizedDescription ?? "?")"] }
        done.signal()
    }.resume()
    done.wait()
    return out
}

func handle(_ line: Data) -> [String: Any] {
    guard let r = try? JSONSerialization.jsonObject(with: line) as? [String: Any], let op = r["op"] as? String else {
        return ["error": "bad request"]
    }
    switch op {
    case "status":
        return ["unlocked": unlocked != nil, "names": (unlocked?.keys).map { Array($0).sorted() } ?? []]
    case "unlock":
        return ["result": unlock()]
    case "verify":                                      // lets the caller delete a plaintext copy, without seeing it
        guard let name = r["name"] as? String, let want = r["sha256"] as? String else { return ["error": "bad request"] }
        if unlocked == nil, unlock() != "unlocked" { return ["error": "locked"] }
        guard let s = unlocked?[name] else { return ["match": false] }
        let got = SHA256.hash(data: s.value).map { String(format: "%02x", $0) }.joined()
        return ["match": got == want.lowercased()]
    case "fetch":
        return fetch(r)
    default:
        return ["error": "unknown op"]
    }
}

func serve() -> Never {
    privateDirs()
    unlink(socketPath)
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    withUnsafeMutableBytes(of: &addr.sun_path) { p in
        for (i, b) in socketPath.utf8.prefix(p.count - 1).enumerated() { p[i] = b }
    }
    let old = umask(0o077)
    guard withUnsafePointer(to: &addr, { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }) == 0, listen(fd, 16) == 0 else { die("socket") }
    umask(old)
    chmod(socketPath, 0o600)
    let hasSecrets = ((try? fm.contentsOfDirectory(atPath: secretsDir.path)) ?? []).contains { $0.hasSuffix(".sealed") }
    if hasSecrets { _ = unlock() }                      // the one touch, right after login
    while true {
        let c = accept(fd, nil, nil)
        if c < 0 { continue }
        var uid = uid_t(0), gid = gid_t(0)
        if getpeereid(c, &uid, &gid) != 0 || uid != getuid() { close(c); continue }
        var buf = Data(), byte = [UInt8](repeating: 0, count: 65536)
        while !buf.contains(10) && buf.count < 2_000_000 {
            let n = read(c, &byte, byte.count)
            if n <= 0 { break }
            buf.append(contentsOf: byte[0..<n])
        }
        var reply = (try? JSONSerialization.data(withJSONObject: handle(buf.split(separator: 10).first.map { Data($0) } ?? Data()))) ?? Data()
        reply.append(10)
        _ = reply.withUnsafeBytes { write(c, $0.baseAddress, reply.count) }
        close(c)
    }
}

let args = CommandLine.arguments
switch args.count > 1 ? args[1] : "" {
case "init":
    do { try makeKey() } catch { die("init: \(error)") }
case "seal" where args.count == 4:
    let hosts = args[3].split(separator: ",").map { String($0).lowercased() }.filter { !$0.isEmpty }
    let secret = FileHandle.standardInput.readDataToEndOfFile()
    if hosts.isEmpty || secret.isEmpty || args[2].contains("/") { die("seal NAME HOST[,HOST] < secret") }
    do { try seal(name: args[2], hosts: hosts, secret: secret); print("sealed") } catch { die("seal: \(error)") }
case "serve":
    serve()
default:
    die("usage: hypernym-vault init | seal NAME HOSTS | serve")
}
