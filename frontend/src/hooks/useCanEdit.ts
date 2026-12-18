import { useAuth } from "../context/AuthContext";
import { canAccess } from "../lib/adminAccess";
import type { SupervisorSection } from "../types";

/** Admin always; a supervisor only when their section is switched to Edit (the backend enforces it too). */
export function useCanEdit(section: SupervisorSection): boolean {
  return canAccess(useAuth().user, section, "edit");
}
