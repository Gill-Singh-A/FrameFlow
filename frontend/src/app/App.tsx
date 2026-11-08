import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes, useParams } from "react-router";
import { ApiError } from "../api/client";
import { AuthGate } from "../features/auth/AuthGate";
import { DetailPage } from "../features/details/DetailPage";
import { HomePage } from "../features/home/HomePage";
import { BrowsePage, GenrePage } from "../features/library/BrowsePage";
import { MyListPage } from "../features/library/MyListPage";
import { NotFoundPage } from "../features/library/NotFoundPage";
import { PlayerPage } from "../features/player/PlayerPage";
import { SearchPage } from "../features/search/SearchPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { SourcesPage } from "../features/sources/SourcesPage";
import { Layout } from "./Layout";

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: (count, error) =>
          count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      },
    },
  });
}

/** A new session ID remounts the player, so a switch starts from clean state. */
function PlayerRoute() {
  const { id = "" } = useParams();
  return <PlayerPage key={id} />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="watch/:id" element={<PlayerRoute />} />
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        <Route
          path="movies"
          element={
            <BrowsePage
              key="movie"
              type="movie"
              title="Movies"
              empty="Movies you add will appear here."
            />
          }
        />
        <Route
          path="series"
          element={
            <BrowsePage
              key="series"
              type="series"
              title="Series"
              empty="Series you add will appear here."
            />
          }
        />
        <Route
          path="documentaries"
          element={
            <BrowsePage
              key="documentary"
              type="documentary"
              title="Documentaries"
              empty="Documentary films and series you add will appear here."
            />
          }
        />
        <Route path="genre/:name" element={<GenrePage />} />
        <Route path="my-list" element={<MyListPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="title/:id" element={<DetailPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="sources" element={<SourcesPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

const queryClient = createQueryClient();

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthGate>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthGate>
    </QueryClientProvider>
  );
}
