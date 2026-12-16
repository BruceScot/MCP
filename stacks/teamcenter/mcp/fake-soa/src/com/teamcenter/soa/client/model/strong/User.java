package com.teamcenter.soa.client.model.strong;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: strong type User. */
public interface User extends ModelObject {
    String get_user_id() throws NotLoadedException;

    Folder get_home_folder() throws NotLoadedException;
}
