package com.teamcenter.services.strong.core;

import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidCredentialsException;
import com.teamcenter.schemas.soa._2006_03.exceptions.ServiceException;
import com.teamcenter.services.strong.core._2006_03.Session;
import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.User;
import java.util.LinkedHashMap;
import kbe.fakesoa.FakeServiceData;
import kbe.fakesoa.FakeStore;

/** Fake SOA: SessionService (login / logout against the simulator store). */
public class SessionService {
    private final Connection conn;

    private SessionService(Connection conn) {
        this.conn = conn;
    }

    public static SessionService getService(Connection conn) {
        return new SessionService(conn);
    }

    public Session.LoginResponse login(String user, String password, String group, String role, String locale,
                                       String discriminator) throws InvalidCredentialsException {
        FakeStore st = FakeStore.get().read();
        String uid = st.userUid(user);
        if (uid == null || !String.valueOf(password).equals(st.prop(uid, "password"))) {
            throw new InvalidCredentialsException("The login attempt failed: either the user ID or the password is invalid.");
        }
        conn.setLoggedInUser(uid);
        Session.LoginResponse r = new Session.LoginResponse();
        r.user = (User) conn.object(uid);
        r.serverInfo = new LinkedHashMap<>();
        r.serverInfo.put("Version", "Teamcenter simulator (KBE fake-soa)");
        r.serverInfo.put("HostName", conn.getHostPath());
        r.serviceData = new FakeServiceData();
        return r;
    }

    public ServiceData logout() throws ServiceException {
        conn.setLoggedInUser(null);
        return new FakeServiceData();
    }
}
