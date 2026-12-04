package com.teamcenter.services.strong.core._2006_03;

import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.User;
import java.util.Map;

/** Fake SOA: Session data types (release 2006_03). */
public class Session {
    public static class LoginResponse {
        public User user;
        public Map<String, String> serverInfo;
        public ServiceData serviceData;
    }
}
