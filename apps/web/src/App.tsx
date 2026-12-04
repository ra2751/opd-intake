import { Kiosk } from './kiosk/Kiosk'
import { AuthProvider } from './staff/auth'
import { usePath } from './staff/router'
import { StaffApp } from './staff/StaffApp'

/** "/" is the patient kiosk (no sign-in, nothing in the URL). "/staff/..." is the staff side. */
export function App() {
  const path = usePath()
  if (path === '/staff' || path.startsWith('/staff/')) {
    return (
      <AuthProvider>
        <StaffApp />
      </AuthProvider>
    )
  }
  return <Kiosk />
}
