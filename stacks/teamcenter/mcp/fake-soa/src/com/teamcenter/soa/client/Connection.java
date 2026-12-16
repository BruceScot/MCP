package com.teamcenter.soa.client;

import com.teamcenter.soa.client.model.ModelObject;
import java.util.HashMap;
import java.util.Map;
import kbe.fakesoa.FakeObject;
import kbe.fakesoa.FakeStore;

/** Fake SOA: a connection to the simulated Teamcenter (a properties file, see kbe.fakesoa.FakeStore). */
public class Connection {
    private final String hostPath;
    private final CredentialManager credentialManager;
    private final Map<String, FakeObject> cache = new HashMap<>();
    private String user;

    public Connection(String hostPath, CredentialManager credentialManager, String binding, String protocol) {
        this.hostPath = hostPath;
        this.credentialManager = credentialManager;
    }

    public String getHostPath() {
        return hostPath;
    }

    public CredentialManager getCredentialManager() {
        return credentialManager;
    }

    /** simulator internals */
    public FakeStore store() {
        return FakeStore.get();
    }

    public String loggedInUser() {
        return user;
    }

    public void setLoggedInUser(String user) {
        this.user = user;
    }

    public void requireLogin() {
        if (user == null) throw new IllegalStateException("not logged in (call SessionService.login first)");
    }

    public ModelObject object(String uid) {
        FakeObject o = cache.get(uid);
        if (o == null) {
            o = FakeObject.create(this, uid, store().type(uid));
            cache.put(uid, o);
        }
        return o;
    }
}
