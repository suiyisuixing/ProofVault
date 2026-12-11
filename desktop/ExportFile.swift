import Foundation

struct ExportFile {
    let filename: String
    let fileExtension: String
    private let bytes: Data

    init?(filename: String, content: String, encoding: String) {
        let basename = (filename as NSString).lastPathComponent
        let suffix = (basename as NSString).pathExtension.lowercased()
        let base64Only = ["zip", "pdf", "xlsx", "docx", "txt", "bin"].contains(suffix)
        guard base64Only || ["md", "csv", "json", "html"].contains(suffix) else { return nil }
        let data: Data
        switch encoding {
        case "base64":
            guard let decoded = Data(base64Encoded: content) else { return nil }
            data = decoded
        case "utf-8":
            guard !base64Only else { return nil }
            data = Data(content.utf8)
        default:
            return nil
        }
        self.filename = basename
        self.fileExtension = suffix
        self.bytes = data
    }

    func write(to target: URL) throws {
        try bytes.write(to: target, options: .atomic)
    }
}
