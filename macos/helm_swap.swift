// Claude Helm 更新器原子交换 / 启动工具。
// 用法：
//   helm-swap swap <path-a> <path-b>   （兼容旧调用 helm-swap <path-a> <path-b>）
//   helm-swap launch <app-path>        打开 App 并输出其精确 PID
//   helm-swap health <port> <version> <pid>  结构化检查 /api/diagnostics
import AppKit
import Darwin
import Foundation

func usage() -> Never {
    fputs("usage: helm-swap swap <path-a> <path-b> | helm-swap launch <app-path>\n", stderr)
    exit(2)
}

func doSwap(_ a: String, _ b: String) -> Never {
    if renamex_np(a, b, UInt32(RENAME_SWAP)) != 0 {
        perror("helm-swap renamex_np(RENAME_SWAP)")
        exit(1)
    }
    sync()
    exit(0)
}

func doLaunch(_ appPath: String) -> Never {
    let url = URL(fileURLWithPath: appPath)
    let sem = DispatchSemaphore(value: 0)
    var outPid: Int32 = 0
    var errText = ""
    let cfg = NSWorkspace.OpenConfiguration()
    cfg.activates = true
    cfg.createsNewApplicationInstance = true
    NSWorkspace.shared.openApplication(at: url, configuration: cfg) { app, err in
        if let app = app {
            outPid = app.processIdentifier
        } else {
            errText = err?.localizedDescription ?? "unknown error"
        }
        sem.signal()
    }
    if sem.wait(timeout: .now() + 15) == .success, outPid > 0 {
        print(outPid)
        exit(0)
    }
    fputs("helm-swap launch failed: \(errText)\n", stderr)
    exit(1)
}

func doHealth(_ port: String, _ expectedVersion: String, _ expectedPid: String) -> Never {
    guard let url = URL(string: "http://127.0.0.1:\(port)/api/diagnostics") else { exit(1) }
    var req = URLRequest(url: url)
    req.timeoutInterval = 2
    req.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    URLSession.shared.dataTask(with: req) { data, resp, _ in
        defer { sem.signal() }
        guard let data = data, let http = resp as? HTTPURLResponse, http.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let av = obj["app_version"] as? String, av == expectedVersion else { return }
        if expectedPid.isEmpty || expectedPid == "0" {
            ok = true
            return
        }
        if let p = obj["app_pid"] as? Int, String(p) == expectedPid {
            ok = true
        } else if let n = obj["app_pid"] as? NSNumber, String(n.intValue) == expectedPid {
            ok = true
        }
    }.resume()
    if sem.wait(timeout: .now() + 4) == .success && ok {
        exit(0)
    }
    exit(1)
}

let args = CommandLine.arguments
if args.count == 5 && args[1] == "health" {
    doHealth(args[2], args[3], args[4])
} else if args.count == 3 && args[1] == "launch" {
    doLaunch(args[2])
} else if args.count == 3 {
    doSwap(args[1], args[2])
} else if args.count == 4 && args[1] == "swap" {
    doSwap(args[2], args[3])
} else {
    usage()
}
