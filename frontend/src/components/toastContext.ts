import { createContext, use } from "react";

export type ToastKind = "success" | "error";
export type ShowToast = (message: string, kind?: ToastKind) => void;

export const ToastContext = createContext<ShowToast>(() => {});
export const useToast = () => use(ToastContext);
