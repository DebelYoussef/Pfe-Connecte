import { Navigate, Route, Routes, useNavigate } from "react-router-dom";
import Login from "./components/Login";
import Signup from "./components/Signup";
import CompleteProfile from "./components/CompleteProfile";
import ProtectedRoute from "./components/ProtectedRoute";
import TeacherDashboard from "./pages/teacher/TeacherDashboard";
import CompanyLayout from "./components/Company/CompanyLayout";
import CompanyHome from "./components/Company/CompanyHome";
import CompanyOffers from "./components/Company/CompanyOffers";
import CompanyOfferForm from "./components/Company/CompanyOfferForm";
import CompanyOfferDetail from "./components/Company/CompanyOfferDetail";
import CompanyApplications from "./components/Company/CompanyApplications";
import { getUser, homeFor, isAuthenticated, logout } from "./auth";

function PublicOnly({ children }) {
  if (isAuthenticated()) {
    const home = homeFor(getUser()?.role);
    if (home !== "/login") return <Navigate to={home} replace />;
  }
  return children;
}

function Placeholder({ title }) {
  const navigate = useNavigate();
  const user = getUser();
  const name =
    [user?.firstName, user?.lastName].filter(Boolean).join(" ") ||
    user?.companyName ||
    user?.email;
  return (
    <main style={{ padding: "2rem" }}>
      <h1>{title}</h1>
      <p>{name}</p>
      <button
        type="button"
        onClick={() => {
          logout();
          navigate("/login", { replace: true });
        }}
      >
        Se déconnecter
      </button>
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<PublicOnly><Login /></PublicOnly>} />
      <Route path="/signup" element={<PublicOnly><Signup /></PublicOnly>} />
      <Route path="/signup/complete-profile" element={<CompleteProfile />} />
      <Route
        path="/company"
        element={
          <ProtectedRoute roles={["ENT"]}>
            <CompanyLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<CompanyHome />} />
        <Route path="offres" element={<CompanyOffers />} />
        <Route path="offres/nouvelle" element={<CompanyOfferForm />} />
        <Route path="offres/:offerId" element={<CompanyOfferDetail />} />
        <Route path="offres/:offerId/modifier" element={<CompanyOfferForm />} />
        <Route path="candidatures" element={<CompanyApplications />} />
        <Route path="*" element={<Navigate to="/company" replace />} />
      </Route>
      <Route path="/student" element={<ProtectedRoute roles={["ETU"]}><Placeholder title="Espace étudiant" /></ProtectedRoute>} />
      <Route path="/responsable" element={<ProtectedRoute roles={["RESP"]}><Placeholder title="Espace responsable" /></ProtectedRoute>} />
      <Route path="/admin" element={<ProtectedRoute roles={["ADM"]}><Placeholder title="Espace administrateur" /></ProtectedRoute>} />
      <Route
        path="/teacher"
        element={
          <ProtectedRoute roles={["ENS"]}>
            <TeacherDashboard />
          </ProtectedRoute>
        }
      />
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  );
}