// Entry point of the Member 2 Conflict Review page (frontend/conflicts.html).
// A separate page, like the Knowledge Explorer, so Member 1's console is left unchanged.
import React from "react";
import ReactDOM from "react-dom/client";
import "../../../styles.css";
import "../explorer.css";
import "./conflicts.css";
import { ConflictReview } from "./ConflictReview";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConflictReview />
  </React.StrictMode>,
);
