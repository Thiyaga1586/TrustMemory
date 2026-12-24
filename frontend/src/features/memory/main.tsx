// Entry point of the Member 2 Knowledge Explorer page (frontend/knowledge.html).
// A separate page, so Member 1's console (index.html / App.tsx) is left unchanged.
import React from "react";
import ReactDOM from "react-dom/client";
import { KnowledgeExplorer } from "./KnowledgeExplorer";
import "../../styles.css";
import "./explorer.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <KnowledgeExplorer />
  </React.StrictMode>,
);
