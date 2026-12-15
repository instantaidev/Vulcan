import { Link } from "react-router-dom";
import { useAuth } from "../../auth/AuthContext.jsx";
import EmpSettingsPage from "../../employee/pages/SettingsPage.jsx";
import { Card } from "../components.jsx";
import Icon from "../icons.jsx";

// Settings for the management audience: the Employee Settings page, with a "Users & Departments" card first for people
// who may manage members (the persona capability manage-members; design D8 of management-layout-v2).
export default function ManagementSettings() {
  const { profile } = useAuth();
  const can = (profile?.capabilities ?? []).includes("manage-members");
  return (
    <>
      {can && (
        <div className="m-settings-extra">
          <Card id="m-users-card" icon="users" title="Users & Departments"
            subtitle="Add users, change the departments they see, and switch them on or off."
            action={<Link to="/settings/users" className="m-export">Manage users <Icon name="arrow-right" size={16} /></Link>} />
        </div>
      )}
      <EmpSettingsPage />
    </>
  );
}
