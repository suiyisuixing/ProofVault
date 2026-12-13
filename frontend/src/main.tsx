import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import "./index.css";
import { startWriteSession } from "./services/writeSession";

const root = ReactDOM.createRoot(document.getElementById("root")!);
void startWriteSession().then(() => {
  root.render(<React.StrictMode><App /></React.StrictMode>);
}).catch(() => {
  root.render(<p role="alert">启动凭证无效或已过期。请从 ProofVault 应用或启动脚本重新打开。</p>);
});
