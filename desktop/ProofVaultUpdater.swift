import AppKit
import Darwin
import Foundation

private enum HelperFailure: Error {
    case invalidArguments
    case parentStillRunning
    case targetChanged
    case anotherInstance
    case launchRefused
}

private func originalBundle(_ url: URL, device: UInt64, inode: UInt64) -> Bool {
    var status = stat()
    return url.path.withCString { lstat($0, &status) } == 0
        && (status.st_mode & mode_t(S_IFMT)) == mode_t(S_IFDIR)
        && UInt64(status.st_dev) == device && UInt64(status.st_ino) == inode
}

private func running(_ pid: Int32) -> Bool {
    pid > 1 && (kill(pid, 0) == 0 || errno != ESRCH)
}

private func runningInstances(_ identifier: String) -> [NSRunningApplication] {
    NSRunningApplication.runningApplications(withBundleIdentifier: identifier)
        .filter { !$0.isTerminated && running($0.processIdentifier) }
}

private func launch(_ target: URL, identifier: String, dataDirectory: String) throws {
    let opener = Process()
    opener.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    var arguments = ["-n", "--env", "PROOFVAULT_DATA_DIR=\(dataDirectory)"]
    if ProcessInfo.processInfo.environment["PROOFVAULT_OFFLINE"] == "1" {
        arguments += ["--env", "PROOFVAULT_OFFLINE=1"]
    }
    opener.arguments = arguments + [target.path]
    try opener.run()
    opener.waitUntilExit()
    guard opener.terminationStatus == 0 else { throw HelperFailure.launchRefused }

    let expected = target.resolvingSymlinksInPath().path
    let deadline = ProcessInfo.processInfo.systemUptime + 8
    while ProcessInfo.processInfo.systemUptime < deadline {
        if runningInstances(identifier).contains(where: { $0.bundleURL?.resolvingSymlinksInPath().path == expected }) {
            return
        }
        Thread.sleep(forTimeInterval: 0.15)
    }
    throw HelperFailure.launchRefused
}

@main
struct ProofVaultUpdater {
    static func main() {
        do {
            try update(CommandLine.arguments)
        } catch {
            FileHandle.standardError.write(Data("ProofVault update: \(error)\n".utf8))
            exit(EXIT_FAILURE)
        }
    }

    private static func update(_ arguments: [String]) throws {
        guard arguments.count == 8, let parent = Int32(arguments[3]), parent == 0 || parent > 1,
              let engine = Int32(arguments[4]), engine > 1,
              let device = UInt64(arguments[5]), let inode = UInt64(arguments[6]) else {
            throw HelperFailure.invalidArguments
        }
        let target = URL(fileURLWithPath: arguments[1]).standardizedFileURL
        let slot = URL(fileURLWithPath: arguments[2]).standardizedFileURL
        let workspace = slot.deletingLastPathComponent()
        guard workspace.deletingLastPathComponent().path == target.deletingLastPathComponent().path,
              workspace.lastPathComponent.hasPrefix(".proofvault-update-"),
              slot.lastPathComponent == ".\(target.lastPathComponent).backup" else {
            throw HelperFailure.invalidArguments
        }

        var keepBackup = false
        defer {
            if !keepBackup { try? FileManager.default.removeItem(at: workspace) }
        }
        let deadline = ProcessInfo.processInfo.systemUptime + 90
        while running(parent) || running(engine) {
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw HelperFailure.parentStillRunning }
            Thread.sleep(forTimeInterval: 0.15)
        }
        guard originalBundle(target, device: device, inode: inode) else { throw HelperFailure.targetChanged }
        guard let identifier = Bundle(url: target)?.bundleIdentifier else { throw HelperFailure.invalidArguments }
        guard runningInstances(identifier).isEmpty else { throw HelperFailure.anotherInstance }

        do {
            try replaceBundle(at: target, using: slot) {
                try launch(target, identifier: identifier, dataDirectory: arguments[7])
            }
        } catch ReplacementFailure.rollbackFailed(let cause) {
            keepBackup = true
            throw ReplacementFailure.rollbackFailed(cause)
        }
    }
}
