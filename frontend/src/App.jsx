import { Navigate, Route, Routes } from "react-router-dom";
import CompleteProfile from "./components/CompleteProfile";
import CompanyHome from "./components/Company/CompanyHome";
import CompanyApplications from "./components/Company/CompanyApplications";
import CompanyCandidateProfile from "./components/Company/CompanyCandidateProfile";
import CompanyConvention from "./components/Company/CompanyConvention";
import CompanyConventions from "./components/Company/CompanyConventions";
import CompanyJournalDetail from "./components/Company/CompanyJournalDetail";
import CompanyJournals from "./components/Company/CompanyJournals";
import CompanyLayout from "./components/Company/CompanyLayout";
import CompanyOfferDetail from "./components/Company/CompanyOfferDetail";
import CompanyOfferForm from "./components/Company/CompanyOfferForm";
import CompanyOffers from "./components/Company/CompanyOffers";
import CompanyProfile from "./components/Company/CompanyProfile";
import CompanyReports from "./components/Company/CompanyReports";
import Login from "./components/Login";
import ProtectedRoute from "./components/ProtectedRoute";
import Signup from "./components/Signup";
import StudentLayout from "./components/layout/StudentLayout";
import TeacherLayout from "./components/layout/TeacherLayout";
import { getUser, homeFor, isAuthenticated } from "./auth";
import Applications from "./pages/student/Applications";
import Convention from "./pages/student/Convention";
import Home from "./pages/student/Home";
import Journal from "./pages/student/Journal";
import OfferDetail from "./pages/student/OfferDetail";
import Offers from "./pages/student/Offers";
import Profile from "./pages/student/Profile";
import Report from "./pages/student/Report";
import Supervisor from "./pages/student/Supervisor";
import TeacherDashboard from "./pages/teacher/TeacherDashboard";
import TeacherProfile from "./pages/teacher/TeacherProfile";
import TeacherReports from "./pages/teacher/TeacherReports";
import TeacherRequests from "./pages/teacher/TeacherRequests";
import TeacherStudentDetail from "./pages/teacher/TeacherStudentDetail";
import TeacherStudents from "./pages/teacher/TeacherStudents";
import Notifications from "./pages/shared/Notifications";
import ResponsableLayout from "./components/layout/ResponsableLayout";
import ResponsableHome from "./pages/responsable/ResponsableHome";
import ResponsableConventions from "./pages/responsable/ResponsableConventions";
import ResponsableConventionDetail from "./pages/responsable/ResponsableConventionDetail";
import ResponsableEncadrement from "./pages/responsable/ResponsableEncadrement";
import ResponsableTemplate from "./pages/responsable/ResponsableTemplate";
import ResponsableDeadline from "./pages/responsable/ResponsableDeadline";
import ResponsableProfile from "./pages/responsable/ResponsableProfile";
import ResponsablePlaceholder from "./pages/responsable/ResponsablePlaceholder";
import AdminLayout from "./components/layout/AdminLayout";
import AdminUsers from "./pages/admin/AdminUsers";
import AdminInstitutions from "./pages/admin/AdminInstitutions";
import AdminInstitutionDetail from "./pages/admin/AdminInstitutionDetail";
import AdminHome from "./pages/admin/AdminHome";
import VerifyConvention from "./pages/public/VerifyConvention";
import Landing from "./pages/public/Landing";
import AuthCallback from "./pages/AuthCallback";

function PublicOnly({ children }) {
  if (isAuthenticated()) {
    const home = homeFor(getUser()?.role);
    if (home !== "/login") return <Navigate to={home} replace />;
  }
  return children;
}

export default function App() {
  return (
    <Routes>
      <Route path="/verify/:id" element={<VerifyConvention />} />
      <Route path="/auth/callback" element={<AuthCallback />} />
      <Route
        path="/login"
        element={
          <PublicOnly>
            <Login />
          </PublicOnly>
        }
      />
      <Route
        path="/signup"
        element={
          <PublicOnly>
            <Signup />
          </PublicOnly>
        }
      />
      <Route path="/signup/complete-profile" element={<CompleteProfile />} />

      <Route
        element={
          <ProtectedRoute roles={["ETU"]}>
            <StudentLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/student" element={<Home />} />
        <Route path="/student/offres" element={<Offers />} />
        <Route path="/student/offres/:offerId" element={<OfferDetail />} />
        <Route path="/student/candidatures" element={<Applications />} />
        <Route path="/student/convention" element={<Convention />} />
        <Route path="/student/encadrant" element={<Supervisor />} />
        <Route path="/student/journal" element={<Journal />} />
        <Route path="/student/rapport" element={<Report />} />
        <Route path="/student/notifications" element={<Notifications />} />
        <Route path="/student/profil" element={<Profile />} />
      </Route>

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
        <Route
          path="offres/nouvelle"
          element={<CompanyOfferForm />}
        />
        <Route
          path="offres/:offerId"
          element={<CompanyOfferDetail />}
        />
        <Route
          path="offres/:offerId/modifier"
          element={<CompanyOfferForm />}
        />
        <Route
          path="candidatures"
          element={<CompanyApplications />}
        />
        <Route
          path="candidatures/:offerId/:studentId"
          element={<CompanyCandidateProfile />}
        />
        <Route
          path="conventions"
          element={<CompanyConventions />}
        />
        <Route
          path="conventions/:conventionId"
          element={<CompanyConvention />}
        />
        <Route path="journaux" element={<CompanyJournals />} />
        <Route
          path="journaux/:studentId"
          element={<CompanyJournalDetail />}
        />
        <Route path="rapports" element={<CompanyReports />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="profil" element={<CompanyProfile />} />
        <Route path="profile" element={<Navigate to="/company/profil" replace />} />
      </Route>

      <Route
        path="/teacher"
        element={
          <ProtectedRoute roles={["ENS"]}>
            <TeacherLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<TeacherDashboard />} />
        <Route path="etudiants" element={<TeacherStudents />} />
        <Route
          path="etudiants/:studentId"
          element={<TeacherStudentDetail />}
        />
        <Route path="demandes" element={<TeacherRequests />} />
        <Route path="rapports" element={<TeacherReports />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="profil" element={<TeacherProfile />} />
      </Route>

      <Route
        path="/responsable"
        element={
          <ProtectedRoute roles={["RESP"]}>
            <ResponsableLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<ResponsableHome />} />
        <Route path="conventions" element={<ResponsableConventions />} />
        <Route path="conventions/:conventionId" element={<ResponsableConventionDetail />} />
        <Route path="encadrement" element={<ResponsableEncadrement />} />
        <Route path="modele" element={<ResponsableTemplate />} />
        <Route path="echeance" element={<ResponsableDeadline />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="profil" element={<ResponsableProfile />} />
        <Route path="*" element={<ResponsablePlaceholder />} />
      </Route>
      <Route
        path="/admin"
        element={
          <ProtectedRoute roles={["ADM"]}>
            <AdminLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<AdminHome />} />
        <Route path="comptes" element={<AdminUsers />} />
        <Route path="etablissements" element={<AdminInstitutions />} />
        <Route path="notifications" element={<Notifications />} />
        <Route
          path="etablissements/:institutionId"
          element={<AdminInstitutionDetail />}
        />
      </Route>
      <Route
        path="/"
        element={
          <PublicOnly>
            <Landing />
          </PublicOnly>
        }
      />
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  );
}
