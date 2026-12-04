package com.teamcenter.soa.client;

import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidCredentialsException;
import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidUserException;
import com.teamcenter.soa.exceptions.CanceledOperationException;

public interface CredentialManager {
    int getCredentialType();

    String[] getCredentials(InvalidCredentialsException e) throws CanceledOperationException;

    String[] getCredentials(InvalidUserException e) throws CanceledOperationException;

    void setGroupRole(String group, String role);

    void setUserPassword(String user, String password, String discriminator);
}
