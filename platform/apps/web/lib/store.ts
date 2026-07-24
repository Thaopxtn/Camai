import {create} from "zustand";

type Store = {
  sidebarOpen: boolean;
  theme: "dark" | "light";
  grid: number;
  toggleSidebar: () => void;
  toggleTheme: () => void;
  setGrid: (grid: number) => void;
};

export const useConsoleStore = create<Store>((set) => ({
  sidebarOpen: true,
  theme: "dark",
  grid: 4,
  toggleSidebar: () => set((state) => ({sidebarOpen: !state.sidebarOpen})),
  toggleTheme: () => set((state) => ({theme: state.theme === "dark" ? "light" : "dark"})),
  setGrid: (grid) => set({grid}),
}));
