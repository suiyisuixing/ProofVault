import Darwin
import Foundation

enum ReplacementFailure: Error {
    case invalidDirectories
    case atomicSwap(Int32)
    case restartFailed(any Error)
    case rollbackFailed(any Error)
}

private func requireDirectory(_ url: URL) throws {
    let attributes = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
    guard attributes.isDirectory == true, attributes.isSymbolicLink != true else {
        throw ReplacementFailure.invalidDirectories
    }
}

private func swapDirectories(_ first: URL, _ second: URL) throws {
    let result = first.path.withCString { left in
        second.path.withCString { right in
            renamex_np(left, right, UInt32(RENAME_SWAP))
        }
    }
    if result != 0 { throw ReplacementFailure.atomicSwap(errno) }
}

func replaceBundle(at target: URL, using backupSlot: URL, launch: () throws -> Void) throws {
    try requireDirectory(target)
    try requireDirectory(backupSlot)
    // The slot holds the new app before the exchange and the complete old app afterwards.
    try swapDirectories(target, backupSlot)
    do {
        try launch()
    } catch {
        let launchError = error
        do {
            try swapDirectories(target, backupSlot)
        } catch {
            throw ReplacementFailure.rollbackFailed(error)
        }
        throw ReplacementFailure.restartFailed(launchError)
    }
}
