import Foundation

struct ExportFile {
    let filename: String
    let fileExtension: String
    private let bytes: Data

    init?(filename: String, content: String, encoding: String) {
        let basename = (filename as NSString).lastPathComponent
        let suffix = (basename as NSString).pathExtension.lowercased()
        guard ["md", "csv", "json", "zip"].contains(suffix) else { return nil }
        let data: Data
        switch encoding {
        case "base64":
            guard let decoded = Data(base64Encoded: content) else { return nil }
            data = decoded
        case "utf-8":
            guard suffix != "zip" else { return nil }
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
